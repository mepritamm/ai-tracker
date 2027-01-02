"""OFFLINE render smoke for the ASSEMBLED dashboard page.

Why this file exists
--------------------
A render-time JS exception once shipped past the whole gate: opening a session
in the Control Room showed "Loading session..." and then every detail panel was
empty.  The Python suite was green because no test ever executed the assembled
page's render path end to end.

This test builds the page exactly as ``bob.page.build_page()`` serves it
(shared js, app.js, then the sorted ``ext_*.js`` files), runs that real bundle in
node under a small DOM shim (``tests/fixtures/render_smoke/dom_shim.js``), feeds
it realistic session-detail payloads produced by the real Claude and Auggie
parsers, and drives BOTH detail renderers:

* the Control Room (``CR.detail.mount`` + ``CR.detail.update``), and
* the classic dashboard (``render(d)`` from app.js).

It asserts, for both providers, both views, light and dark:

* the bundle loads with no uncaught exception / console.error and the LAST ext
  file executed (the ``window.ExtVT`` sentinel);
* every panel that has fixture data renders real content;
* Config's "Progress view" shows exactly one of Heartbeat / Progress spine;
* no raw aria/tooltip label text ("Context history data") is a visible text node;
* render-time exceptions are caught, so a panel cannot silently blank the view.

The fixtures are synthetic (no real user transcript content).  They are parsed
by the real producers at test time, so the payload shape cannot drift from what
the SPA actually receives.

Set ``BOB_RENDER_SMOKE_WEB_DIR`` to A/B the same smoke against another
web/ directory (used to prove the eval is red on the pre-fix tree).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
_FIX = os.path.join(_TESTS_DIR, "fixtures", "render_smoke")
_HAS_NODE = shutil.which("node") is not None

sys.path.insert(0, _ROOT)
from bob import config, page  # noqa: E402
from bob.util import permission_decision  # noqa: E402

_LABEL = "Context history data"
_PLAN_STATUS_LABEL = "Awaiting your review"
# Text that must never be visible on a plan surface: unfilled values and the
# hidden aria/tooltip labels the panels carry.
_PLAN_LEAKS = ("undefined", "null", "[object Object]", "NaN", _LABEL,
               "Plan revisions", "Read the plan in a wide dialog")
_RAW_STATUS = re.compile(r"\b(?:awaiting|replied|building|unknown)\b")
_PLAN_BODY = (
    "# Demo plan\n\n"
    "Ship the **plan card** with the full body.\n\n"
    "## Steps\n\n"
    "- read the plan\n"
    "- resume the session\n"
)


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _static_body(web_dir):
    """The body markup of the assembled page, minus the app script placeholder.

    Parsed by the DOM shim so the classic renderer sees the real nesting
    (``card_narr`` contains ``narr``, ``.actcol`` exists, ...), not a flat bag
    of ids.
    """
    idx = _read(os.path.join(web_dir, "index.html"))
    m = re.search(r"<body[^>]*>(.*)</body>", idx, re.S)
    body = m.group(1) if m else ""
    return body.replace("<script>__JS__</script>", "")


def _build_page(web_dir):
    """build_page() against an arbitrary web/ dir (default: the live tree)."""
    old = page._WEB
    page._WEB = web_dir
    try:
        return page.build_page()
    finally:
        page._WEB = old


def _bundle_from(html):
    # Every inline script in document order: the head first-paint script, then
    # the application bundle (shared.js + app.js + sorted ext_*.js). This is
    # exactly the order the browser executes them.
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    if not scripts:
        raise AssertionError("assembled page has no <script> bundle")
    return "\n".join(scripts)


def _fixture_details():
    """Run the real providers on the synthetic logs and return detail dicts."""
    tmp = tempfile.mkdtemp(prefix="render-smoke-")
    # config is process-global; restore every key we touch.
    patches = []

    def put(name, value):
        p = mock.patch.object(config, name, value)
        p.start()
        patches.append(p)

    try:
        for d in ("tasks", "jobs", "projects", "sessions"):
            os.makedirs(os.path.join(tmp, d), exist_ok=True)
        for name, sub in (("TASKS_DIR", "tasks"), ("JOBS_DIR", "jobs"),
                          ("PROJECTS", "projects"), ("LIVE_SESSIONS_DIR", "sessions")):
            put(name, os.path.join(tmp, sub))
        put("LIVE_WINDOW", 300)
        for name in ("CLAUDE_JSON", "DAEMON_ROSTER", "NOTE_QUEUE_FILE", "NOTES_FILE",
                     "FLAGS_FILE", "PINS_FILE", "HIDDEN_FILE", "TITLES_FILE",
                     "TITLE_SYNC_FILE", "FORKS_FILE", "MODEL_KEEP_FILE", "SEEN_FILE",
                     "PROMPTS_FILE", "CONFIG_FILE", "LAST_LOGIN_FILE"):
            put(name, os.path.join(tmp, name.lower() + ".json"))
        # One queued note so the Control Room's "Notes" panel has data.
        with open(os.path.join(tmp, "notes_file.json"), "w", encoding="utf-8") as fh:
            json.dump({"demo-claude": [{"id": "i0", "text": "Remember the fixture note", "pushed": False}]}, fh)
        aug = os.path.join(tmp, "augment")
        shutil.copytree(os.path.join(_FIX, "auggie"), aug)
        put("AUGMENT_DIR", aug)
        put("AUGGIE_SESSIONS", os.path.join(aug, "sessions"))
        claude_dir = os.path.join(tmp, "claude")
        shutil.copytree(os.path.join(_FIX, "claude"), claude_dir)
        # agents_bg's "running" is mtime-derived: make the fixture agent live
        # now, or it silently ages into "finished" (and behind the disclosure).
        os.utime(os.path.join(claude_dir, "demo-claude", "subagents", "agent-abc123.jsonl"), None)

        from bob.providers.claude import parse_session
        from bob.providers.auggie import parse_auggie, _AUGGIE_LIST_CACHE, _AUGGIE_BILL_CACHE
        _AUGGIE_LIST_CACHE.clear()
        _AUGGIE_BILL_CACHE.clear()

        claude = parse_session(os.path.join(claude_dir, "demo-claude.jsonl"))
        auggie = parse_auggie("demo-aug")
        if not claude or not auggie:
            raise AssertionError("fixture producers returned no detail")
        claude["id"] = "demo-claude"
        auggie["id"] = "auggie:demo-aug"
        auggie.setdefault("meta", {}).setdefault("sessionId", "demo-aug")
        # Plan fixture: awaiting, so the classic card renders the full body and
        # the inline diff stays hidden (no /api/plan fetch from the smoke).
        claude["plan"] = {
            "path": "/Users/demo/.claude/plans/demo-claude-drafts/plan-for-review.md",
            "kind": "draft",
            "title": "Demo plan",
            "body": _PLAN_BODY,
            "truncated": False,
            "updated_at": 1782122500,
            "status": "awaiting",
            "status_label": _PLAN_STATUS_LABEL,
            "revisions": [
                {"n": 1, "t": "2026-06-22T09:00:00Z", "tool": "Write", "by": "session",
                 "agent": None, "added": 6, "removed": 0, "has_body": True},
            ],
            "edited_outside": False,
            "edited_outside_at": None,
        }
        # The list-row shape (registry.all_sessions) for the rail badge.
        plan_row = {
            "id": "demo-claude",
            "title": "Demo plan session",
            "project": "demo",
            "mtime": 1782122520,
            "source": "claude",
            "unread": True,
            "plan": {"at": 1782122500, "unread": True, "status": "awaiting",
                     "status_label": _PLAN_STATUS_LABEL},
        }
        # Fixed clock: the fixtures' timestamps are fixed, so "now" must be too.
        claude["now"] = 1782122600
        claude["mtime"] = 1782122520
        auggie["now"] = 1782539300
        auggie["mtime"] = 1782539290
        # P2 control-inventory: extend the Claude fixture to carry the optional
        # parts the inventory's conditional entries key on — cost, artifacts,
        # images, a fork, links, a shell, a permission decision and a stale MCP
        # config — so test_every_detail_control_still_renders can assert them.
        claude["cost"] = claude.get("cost") or {"total": 0.42, "currency": "USD"}
        claude["artifacts"] = [{"slug": "demo-artifact", "title": "Demo artifact",
                                "url": "https://claude.ai/artifact/demo",
                                "at": "2026-06-22T09:10:00Z"}]
        auggie["artifacts"] = []
        claude["images"] = [{"ref": "0:0"}]
        # A fork lineage is the TOP-LEVEL continued_from the fork card actually
        # reads (renderForkBanner), not a nested `fork` object it never sees.
        claude["continued_from"] = "demo-original"
        claude["links"] = claude.get("links") or [{"url": "https://example.com/pull/7", "title": "PR #7"}]
        claude["shells"] = [{"id": "sh-1", "cmd": "pytest", "running": True}]
        # A real permission decision (util.permission_decision's shape), not an
        # invented {permission, kind} object: the renderer keys on `open` and
        # `questions[]`.
        claude["decisions"] = list(claude.get("decisions") or []) + [
            permission_decision("2026-06-22T09:05:00+00:00",
                                {"tool": "Bash", "cmd": "pytest -q"}, 1)
        ]
        claude["mcp"] = dict(claude.get("mcp") or {})
        claude["mcp"]["stale"] = True
        claude["mcp"]["servers"] = [{"name": "demo-mcp", "stale": True}]
        # Server-owned reload policy (registry.mcp_reload_hint): allowed renders
        # the "Reload MCP" button; without it the reload control is absent.
        claude["mcp"]["reload"] = {"kind": "job", "allowed": True,
                                   "commands": ["claude stop abc1234"], "short": "abc1234"}
        # The Plans index page (plans.list_plans' shape) and the one-plan read
        # (/api/plan?id=) its row preview fetches, built from the same plan.
        plan_item = {
            "sid": "demo-claude", "title": "Demo plan", "project": "demo",
            "cwd": "/Users/demo/proj", "path": claude["plan"]["path"], "kind": "draft",
            "updated_at": 1782122500, "status": "awaiting",
            "status_label": _PLAN_STATUS_LABEL, "revisions": None,
            "live": True, "unread": True,
        }
        plans_page = {
            "plans": [plan_item], "total": 1, "offset": 0, "next_offset": None,
            "counts": {"awaiting": 1, "replied": 0, "building": 0, "unknown": 0, "all": 1},
            "projects": ["demo"], "now": 1782122600,
            "totals": {"plans": 1, "artifacts": 1, "artifacts_ready": True,
                       "built_pct": 100, "total": 2},
        }
        plans_one = {"plan": dict(claude["plan"], sid="demo-claude"),
                     "artifacts": list(claude["artifacts"])}
        artifacts_item = {
            "sid": "demo-claude", "title": "Demo plan session", "project": "demo",
            "cwd": "/Users/demo/proj", "live": True, "updated_at": 1782122510,
            "has_plan": True, "artifacts_n": 1,
            "artifacts": list(claude["artifacts"]),
        }
        artifacts_page = {
            "artifacts": [artifacts_item], "total": 1, "offset": 0, "next_offset": None,
            "projects": ["demo"], "now": 1782122600, "note": "",
            "totals": plans_page["totals"],
        }
        # The shared /api/search/all page: one hit of each type, every hit
        # carrying server-computed marks into its snippet and an open target.
        search_all = {
            "q": "plan", "total": 5,
            "counts": {"session": 2, "plan": 1, "artifact": 1, "prompt": 1},
            "truncated": False,
            "hits": [
                # Astral-plane prefix: the server's marks are code-point
                # offsets, so the mark is exactly "plan", never " pla".
                {"type": "session", "id": "demo-claude", "title": "Demo plan session",
                 "snippet": "🚩 plan", "marks": [[2, 6]],
                 "mtime": 1782122520, "project": "demo", "hidden": False,
                 "open": {"target": "session", "args": {"id": "demo-claude"}}},
                {"type": "plan", "id": "demo-plan", "title": "Demo plan",
                 "snippet": "the plan body", "marks": [[4, 8]],
                 "mtime": 1782122500, "project": "demo", "hidden": False,
                 "open": {"target": "plans", "args": {"tab": "plans", "q": "Demo plan"}}},
                {"type": "artifact", "id": "demo-artifact", "title": "Demo artifact",
                 "snippet": "plan artifact", "marks": [[0, 4]],
                 "mtime": 1782122510, "project": "demo", "hidden": False,
                 "open": {"target": "plans", "args": {"tab": "artifacts",
                                                       "q": "Demo plan session"}}},
                {"type": "prompt", "id": "demo-prompt", "title": "Demo prompt",
                 "snippet": "plan the work", "marks": [[0, 4]],
                 "mtime": 1782122400, "project": "demo", "hidden": False,
                 "open": {"target": "config", "args": {"section": "Server"}}},
                # XSS: the snippet must render as TEXT, never as markup.
                {"type": "session", "id": "xss", "title": "XSS",
                 "snippet": "<img src=x onerror=alert(1)>", "marks": [[0, 5]],
                 "mtime": 1782122530, "project": "demo", "hidden": False,
                 "open": {"target": "session", "args": {"id": "xss"}}},
            ],
        }
        return {"claude": claude, "auggie": auggie, "plan_row": plan_row,
                "plans_page": plans_page, "plans_one": plans_one,
                "artifacts_page": artifacts_page, "totals": plans_page["totals"],
                "search_all": search_all}
    finally:
        for p in reversed(patches):
            p.stop()
        shutil.rmtree(tmp, ignore_errors=True)


def _controls_fixture():
    """The committed control-inventory fixture (tests/fixtures/cr_detail_controls.json),
    generated once from the base commit. Each entry: {selector, tag} where tag is
    "always" or a session field that makes the control appear."""
    with open(os.path.join(_TESTS_DIR, "fixtures", "cr_detail_controls.json"), encoding="utf-8") as fh:
        return json.load(fh)["entries"]


def _help_fixture():
    """A deterministic /api/help + /api/help/state pair for the help view.

    Same shape the help exec tests use: every step to do, nothing next, no
    config values. The view's content is server-owned, so the smoke only
    needs a valid manifest/state to render the real HELP.frame path.
    """
    from bob import help_content
    manifest = help_content.manifest()
    steps, guides = {}, {}
    for guide in manifest.get("guides", []):
        gsteps = guide.get("steps", [])
        for step in gsteps:
            steps[guide["id"] + "." + step["id"]] = {
                "status": "todo", "detail": "", "needs": list(step.get("needs") or [])
            }
        guides[guide["id"]] = {
            "done": 0, "total": len(gsteps), "optional_open": 0
        }
    state = {
        "viewer": {"local": True, "readonly": False, "terminal": True},
        "cfg": {}, "steps": steps, "guides": guides, "next": [],
    }
    return manifest, state


# ---------------------------------------------------------------------------
# The driver. It is defined BEFORE the bundle and scheduled with the REAL
# node setTimeout (the shim replaces window.setTimeout with a no-op), so it
# still runs when the bundle throws: a load-time throw must be reported, not
# silently turn into a missing-marker mystery.
# ---------------------------------------------------------------------------
_DRIVER = r"""
var __rsErrs = {};
var __rsPhase = "load";
var __rsLoadThrew = false;
function __rsPush(phase, msg) { (__rsErrs[phase] = __rsErrs[phase] || []).push(String(msg)); }
console.error = function () {
  try {
    __rsPush(__rsPhase, Array.prototype.map.call(arguments, function (x) {
      return String(x && x.stack || x);
    }).join(" "));
  } catch (e) {}
};
process.on("uncaughtException", function (e) {
  __rsLoadThrew = true;
  __rsPush(__rsPhase, "UNCAUGHT " + String(e && e.stack || e));
});
process.on("unhandledRejection", function (e) {
  __rsPush(__rsPhase, "REJECTION " + String(e && e.stack || e));
});
function __rsPhaseRun(name, fn) {
  __rsPhase = name;
  try { fn(); } catch (e) { __rsPush(name, "UNCAUGHT " + String(e && e.stack || e)); }
}
function __rsQ(root, sel) { return root && typeof root.querySelector === "function" ? root.querySelector(sel) : null; }
function __rsAll(root, sel) { return root && typeof root.querySelectorAll === "function" ? root.querySelectorAll(sel) : []; }
function __rsRaw(n) { return n ? n.textContent : ""; }
function __rsVisible(n) {
  if (!n) return "";
  if (n.nodeType === 3) return n.textContent || "";
  if (n.hidden) return "";
  var st = n.style || {};
  if (st.display === "none" || st.visibility === "hidden") return "";
  return (n._children || []).map(__rsVisible).join("");
}
// Visible text with a space between element boundaries, so a word check
// cannot miss a raw key glued to the next node's text ("awaitingv1").
function __rsVisibleSep(n) {
  if (!n) return "";
  if (n.nodeType === 3) return n.textContent || "";
  if (n.hidden) return "";
  var st = n.style || {};
  if (st.display === "none" || st.visibility === "hidden") return "";
  return " " + (n._children || []).map(__rsVisibleSep).join("") + " ";
}
function __rsMaybeInjectLabel(node) {
  if (!window.__INJECT_LABEL__ || !node) return;
  try { node.appendChild(document.createTextNode("Context history data")); } catch (e) {}
}
function __rsObsCR(node) {
  if (!node) return {};
  var header = __rsQ(node, ".crd-header");
  __rsMaybeInjectLabel(header);
  var hb = __rsQ(node, '[data-panel="heartbeat"]');
  var sp = __rsQ(node, '[data-panel="spine"]');
  return {
    timelineRows: __rsAll(node, ".crd-timeline-scroll .crd-entry").length,
    timeline: __rsRaw(__rsQ(node, ".crd-timeline-scroll")),
    files: __rsRaw(__rsQ(node, '.crd-panel[data-panel="files"] .crd-panel-body')),
    commands: __rsRaw(__rsQ(node, '.crd-panel[data-panel="commands"] .crd-panel-body')),
    agents: __rsRaw(__rsQ(node, '.crd-panel[data-panel="agents"] .crd-panel-body')),
    summary: __rsRaw(__rsQ(node, '.crd-panel[data-panel="summary"] .crd-panel-body')),
    decisions: __rsRaw(__rsQ(node, '.crd-panel[data-panel="decisions"] .crd-panel-body')),
    prs: __rsRaw(__rsQ(node, '.crd-panel[data-panel="prs"] .crd-panel-body')),
    links: __rsRaw(__rsQ(node, '.crd-panel[data-panel="links"] .crd-panel-body')),
    plan: __rsRaw(__rsQ(node, '.crd-panel[data-panel="plan"] .crd-panel-body')),
    agentplan: __rsRaw(__rsQ(node, '.crd-panel[data-panel="agentplan"] .crd-panel-body')),
    agentplanCls: (function () {
      var p = __rsQ(node, '.crd-panel[data-panel="agentplan"]');
      return p ? p.className : null;
    })(),
    agentplanStatus: __rsRaw(__rsQ(node, '.crd-panel[data-panel="agentplan"] .planchip')),
    agentplanResume: __rsRaw(__rsQ(node, '.crd-panel[data-panel="agentplan"] .crd-plan-resume')),
    agentplanVisible: __rsVisibleSep(__rsQ(node, '.crd-panel[data-panel="agentplan"] .crd-panel-body')),
    hbHidden: hb ? !!hb.hidden : null,
    spineHidden: sp ? !!sp.hidden : null,
    hbText: __rsRaw(__rsQ(node, "#crd-hb-body")),
    spineText: __rsRaw(__rsQ(node, "#crd-spine-body")),
    spineBar: (function () { var b = __rsQ(node, ".crd-spine-bar"); return b ? b.innerHTML : ""; })(),
    headerText: __rsVisible(header),
    labelInHeader: __rsVisible(header).indexOf("Context history data") >= 0,
    bodyLabel: __rsVisible(node).indexOf("Context history data") >= 0,
    // Final layout facts.
    p2: {
      headerHasRow1Actions: !!__rsQ(node, ".crd-header .crd-row1-actions"),
      headerHasGoal: !!__rsQ(node, ".crd-header .crd-goal"),
      headerHasStatchips: !!__rsQ(node, ".crd-header .crd-statchips"),
      headerHasGoalline: !!__rsQ(node, ".crd-header .crd-goalline"),
      // The overview rides INLINE on the title row (after title/Rename/Pin).
      titleRowHasGoalline: !!__rsQ(node, ".crd-id-row2 .crd-goalline"),
      headerHasIdRow3: !!__rsQ(node, ".crd-header .crd-id-row3"),
      // The band carries ONLY the agent-map + stat-chip row now: the overview is
      // no longer a standalone band row.
      bandHasGoalline: !!__rsQ(node, ".crd-band .crd-goalline"),
      bandHasStatchips: !!__rsQ(node, ".crd-band .crd-statchips"),
      bandHasIdRow3: !!__rsQ(node, ".crd-band .crd-id-row3"),
      // The heartbeat LEAVES the band: it leads the LEFT column, above State.
      bandHasHeartbeat: !!__rsQ(node, ".crd-band [data-panel=heartbeat]"),
      sideHasHeartbeat: !!__rsQ(node, ".crd-col-side [data-panel=heartbeat]"),
      // The spine LEAVES the band too: it shares the heartbeat's slot at the
      // top of the left column (Config -> Progress view picks which shows).
      bandHasSpine: !!__rsQ(node, ".crd-band [data-panel=spine]"),
      // Title-row reading order: the title (h1) precedes the inline overview;
      // Rename/Pin sit between them.
      titleRowOrder: (function () {
        var kids = __rsAll(node, ".crd-id-row2 > *");
        var goal = -1, overview = -1;
        for (var i = 0; i < kids.length; i++) {
          var c = String(kids[i].className || "");
          if (c.indexOf("crd-goal") >= 0 && c.indexOf("crd-goalline") < 0) goal = i;
          if (c.indexOf("crd-goalline") >= 0) overview = i;
        }
        return { goal: goal, overview: overview };
      })(),
      // Left column reading order: the heartbeat panel, then the progress
      // spine (same slot, one shown), then State, then Evidence.
      sideChildOrder: (function () {
        var kids = __rsAll(node, ".crd-col-side > *");
        var hb = -1, spine = -1, state = -1, evid = -1;
        for (var i = 0; i < kids.length; i++) {
          var c = String(kids[i].className || "") + " " + String(kids[i].getAttribute("data-sec") || "");
          if (String(kids[i].getAttribute("data-panel") || "") === "heartbeat") hb = i;
          if (String(kids[i].getAttribute("data-panel") || "") === "spine") spine = i;
          if (c.indexOf("crd-rail-sec") >= 0 && c.indexOf("state") >= 0) state = i;
          if (c.indexOf("crd-rail-sec") >= 0 && c.indexOf("evidence") >= 0) evid = i;
        }
        return { hb: hb, spine: spine, state: state, evidence: evid };
      })(),
      // The band is a direct child of .crd-columns and precedes BOTH columns.
      bandBeforeColumns: (function () {
        var kids = __rsAll(node, ".crd-columns > *");
        var band = -1, convo = -1, side = -1;
        for (var i = 0; i < kids.length; i++) {
          var c = String(kids[i].className || "");
          if (c.indexOf("crd-band") >= 0) band = i;
          if (c.indexOf("crd-col-convo") >= 0) convo = i;
          if (c.indexOf("crd-col-side") >= 0) side = i;
        }
        return band >= 0 && convo >= 0 && side >= 0 && band < convo && band < side;
      })(),
      convoHasNow: !!__rsQ(node, ".crd-col-convo .crd-now"),
      convoHasTimeline: !!__rsQ(node, ".crd-col-convo .crd-timeline-panel"),
      sideHasState: !!__rsQ(node, '.crd-col-side [data-rail-tab="state"]'),
      sideHasEvidence: !!__rsQ(node, '.crd-col-side [data-rail-tab="evidence"]'),
      // The right column's reading order: narration (Now) -> CONVERSATION label
      // -> timeline.
      convoChildOrder: (function () {
        var kids = __rsAll(node, ".crd-col-convo > *");
        var names = [];
        for (var i = 0; i < kids.length; i++) names.push(String(kids[i].className || ""));
        function at(cls) {
          for (var j = 0; j < names.length; j++) {
            if (names[j].indexOf(cls) >= 0) return j;
          }
          return -1;
        }
        return { now: at("crd-now"), eyebrow: at("crd-col-eyebrow"), body: at("crd-col-body") };
      })(),
      // No segmented rail control.
      railSegItems: __rsAll(node, ".crd-rail-seg .ui-seg__item").length,
      // Images sit INSIDE the Evidence group.
      imagesInEvidence: !!__rsQ(node, '[data-rail-tab="evidence"] .crd-images'),
      // The Images card is hidden for a session with no images (Auggie).
      imagesCardHidden: (function () {
        var card = __rsQ(node, '.crd-panel[data-panel="images"]');
        return card ? !!card.hidden : true;
      })(),
      domOrderConvoThenSide: (function () {
        var cols = __rsAll(node, ".crd-columns > .crd-col");
        var names = cols.map(function (c) { return c.className; });
        var ci = -1, si = -1;
        for (var i = 0; i < names.length; i++) {
          if (names[i].indexOf("crd-col-convo") >= 0) ci = i;
          if (names[i].indexOf("crd-col-side") >= 0) si = i;
        }
        return ci >= 0 && si >= 0 && ci < si;
      })(),
      hasColState: !!__rsQ(node, ".crd-col-state"),
      hasColEvidence: !!__rsQ(node, ".crd-col-evidence")
    }
  };
}
function __rsVisibleToCrd(el) {
  // The review's definition of "visible": no `[hidden]` ancestor up to `.crd`.
  // A selector existing in the SKELETON is not enough -- a control hidden by a
  // `hidden` attribute on itself or an ancestor (the fork card, the Images card)
  // is dead to the user.
  var n = el;
  while (n && n.nodeType !== 9) {
    if (n.hidden) return false;
    var cls = n.classList;
    if (cls && typeof cls.contains === "function" && cls.contains("crd")) return true;
    n = n.parentNode;
  }
  return true;
}
function __rsControls(node, session) {
  // For each control-inventory entry, record whether its selector matches at
  // least one element in the mounted detail ({n}) and whether any match is
  // actually visible ({visible}, no [hidden] ancestor up to .crd). The Python
  // side decides which entries must match, and which must be visible.
  var entries = (window.__CONTROLS__ || []);
  var out = {};
  entries.forEach(function (e) {
    var n = 0, visible = false;
    try {
      var hits = __rsAll(node, e.selector);
      n = hits.length;
      for (var i = 0; i < hits.length; i++) {
        if (__rsVisibleToCrd(hits[i])) { visible = true; break; }
      }
    } catch (err) { n = -1; }
    out[e.selector] = { n: n, visible: visible };
  });
  return out;
}
function __rsObsClassic() {
  var hmeta = document.getElementById("hmeta");
  __rsMaybeInjectLabel(hmeta);
  return {
    htitle: __rsRaw(document.getElementById("htitle")),
    narr: __rsRaw(document.getElementById("narr")),
    files: __rsRaw(document.getElementById("files")),
    cmds: __rsRaw(document.getElementById("cmds")),
    todos: __rsRaw(document.getElementById("todos")),
    summary: __rsRaw(document.getElementById("card_summary")),
    agents: __rsRaw(document.getElementById("bg")),
    agentsDisplay: (function () { var b = document.getElementById("bgpanel"); return b ? b.style.display : null; })(),
    decisions: __rsRaw(document.getElementById("dec")),
    prs: __rsRaw(document.getElementById("prs")),
    links: __rsRaw(document.getElementById("links")),
    planbody: __rsRaw(document.getElementById("planbody")),
    planst: __rsRaw(document.getElementById("planst")),
    planres: __rsRaw(document.getElementById("planres")),
    planarts: __rsVisible(document.getElementById("planarts")),
    planVisible: __rsVisibleSep(document.getElementById("card_plan")),
    plancard: (function () {
      var b = document.getElementById("card_plan");
      if (!b) return null;
      return {
        display: b.style.display,
        cls: b.className,
        parent: b.parentNode ? b.parentNode.className : null,
        prev: b.previousElementSibling ? b.previousElementSibling.id : null
      };
    })(),
    hmeta: __rsRaw(hmeta),
    labelInHmeta: __rsVisible(hmeta).indexOf("Context history data") >= 0,
    bodyLabel: __rsVisible(document.body).indexOf("Context history data") >= 0
  };
}
function __rsObsHelp(node) {
  var screen = __rsQ(node, ".cr-help-screen");
  return {
    screen: !!screen,
    title: __rsRaw(__rsQ(node, ".cr-help-title")),
    nav: __rsAll(node, ".cr-help-nav").length,
    guides: __rsAll(node, ".cr-help-guide-card").length,
    nextCards: __rsAll(node, ".cr-help-next-card").length,
    text: __rsVisible(screen),
    label: __rsVisible(screen).indexOf("Context history data") >= 0
  };
}
function __rsDriver() {
  var OUT = {load: {}, providers: {}, help: {}, errors: __rsErrs};
  // The sentinel is appended AFTER the whole assembled bundle (see
  // _run_smoke): it only runs if every shared/app/ext file evaluated to the
  // end, so a throw in any ext_* file leaves it false.
  OUT.load.sentinel = window.__RENDER_SMOKE_BUNDLE_DONE__ === true;
  OUT.load.extVt = !!(window.ExtVT && window.ExtVT.term);
  OUT.load.threw = __rsLoadThrew;
  ["claude", "auggie"].forEach(function (name) {
    var detail = window.__DETAILS__[name];
    var p = {cr: {}, classic: {}};
    OUT.providers[name] = p;
    var root = null, node = null;
    __rsPhaseRun("mount:" + name, function () {
      root = document.createElement("div");
      document.body.appendChild(root);
      var ctx = {
        markdown: function (text) {
          var d = document.createElement("div");
          try { d.innerHTML = (typeof md === "function") ? md(String(text == null ? "" : text)) : String(text || ""); }
          catch (e) { d.textContent = String(text || ""); }
          return d;
        },
        emit: function () {}, on: function () { return function () {}; },
        dialog: function () {}, go: function () {}, toast: function () {}
      };
      window.CR.detail.mount(root, ctx);
      node = root._crDetail && root._crDetail.node;
      p.cr.mounted = !!node;
      p.cr.mountedState = node ? {
        hbHidden: (function () { var x = __rsQ(node, '[data-panel="heartbeat"]'); return x ? !!x.hidden : null; })(),
        spineHidden: (function () { var x = __rsQ(node, '[data-panel="spine"]'); return x ? !!x.hidden : null; })()
      } : null;
    });
    __rsPhaseRun("heartbeat:" + name, function () {
      localStorage.setItem("cr.progressView", JSON.stringify("heartbeat"));
      window.CR.detail.update({session: detail, sid: detail.id, now: detail.now, refreshing: false});
      p.cr.heartbeat = __rsObsCR(node);
      p.cr.controls = __rsControls(node, detail);
    });
    __rsPhaseRun("spine:" + name, function () {
      localStorage.setItem("cr.progressView", JSON.stringify("spine"));
      window.CR.detail.update({session: detail, sid: detail.id, now: detail.now, refreshing: false});
      p.cr.spine = __rsObsCR(node);
      // Merge the spine-phase controls into the heartbeat-phase capture so the
      // inventory sees the spine's own controls (spine-now/segment/span), which
      // only render when the spine is the progress view.
      var spineControls = __rsControls(node, detail);
      Object.keys(spineControls).forEach(function (k) {
        var cur = p.cr.controls[k];
        if (cur === undefined || !cur || cur.n < 1) p.cr.controls[k] = spineControls[k];
      });
    });
    // M3: prove three moved controls are actually WIRED, not merely present in
    // the skeleton. Each click must have its real effect.
    if (name === "claude") {
      __rsPhaseRun("clicks:" + name, function () {
        var c = {};
        // 1. The "N agents running" pill expands the agents panel.
        var pill = __rsQ(node, ".crd-pill-agents");
        var agents = __rsQ(node, '.crd-panel[data-panel="agents"]');
        c.pillVisible = pill ? __rsVisibleToCrd(pill) : false;
        c.agentsBeforeCollapsed = agents ? agents.classList.contains("is-collapsed") : null;
        if (pill) pill.click();
        c.agentsAfterCollapsed = agents ? agents.classList.contains("is-collapsed") : null;
        // 2. The overview line toggles open.
        var gl = __rsQ(node, ".crd-goalline");
        if (gl) gl.click();
        c.goalOpen = gl ? gl.classList.contains("crd-goal-open") : false;
        // 3. A cross-view "open this session at that panel" reveal scrolls the
        //    agent-plan panel into view. UI.nav's 'session' handler calls exactly
        //    this seam (revealPanel -> revealPending -> scrollIntoView); the nav
        //    bus is not registered in this harness (boot's init timer is a no-op
        //    here), so drive the seam the handler uses.
        var ap = __rsQ(node, '.crd-panel[data-panel="agentplan"]');
        if (ap) {
          ap._scrolledIntoView = false;
          if (window.CR && CR.detail && typeof CR.detail.revealPanel === "function") {
            CR.detail.revealPanel(detail.id, "agentplan");
          }
        }
        c.revealScrolled = ap ? !!ap._scrolledIntoView : false;
        p.cr.clicks = c;
      });
    }
    __rsPhaseRun("classic:" + name, function () {
      cur = detail.id;
      dSid = detail.id;
      lastData = detail;
      if (typeof sessCachePut === "function") sessCachePut(detail.id, detail);
      render(detail);
      p.classic = __rsObsClassic();
    });
  });
  __rsPhaseRun("models", function () {
    var mroot = document.createElement("div");
    document.body.appendChild(mroot);
    var snippet = "SHELL LINE\n\nand change the last line from `claude \"$@\"` to `claude ${GWARGS[@]+\"${GWARGS[@]}\"} \"$@\"`.";
    var node = window.ExtModels.wrappers({wrappers: [{name: "claude-mix", path: "/bin/claude-mix",
      kind: "mix", bg_parity: "tracker", bg_parity_snippet: snippet}], create_ready: true},
      function () {}, function () {});
    mroot.appendChild(node);
    var det = __rsQ(mroot, ".mixbg-details"), head = __rsQ(mroot, ".mixbg-head");
    OUT.models = {
      details: __rsAll(mroot, ".mixbg-details").length,
      collapsed: det ? !det.open : null,
      label: __rsRaw(__rsQ(mroot, ".mixbg-title")),
      code: __rsRaw(__rsQ(mroot, ".mixbg-pre")),
      steps: __rsAll(mroot, ".mixbg-step").length,
      copyInHead: head ? __rsAll(head, ".mixbg-copy").length : 0
    };
  });
  __rsPhaseRun("help", function () {
    var hroot = document.createElement("div");
    document.body.appendChild(hroot);
    window.CR.help.setData(window.__HELP_MANIFEST__, window.__HELP_STATE__);
    window.CR.help.mount(hroot, {});
    window.location.hash = "#help";
    window.CR.help.route();
    OUT.help = __rsObsHelp(hroot);
  });
  __rsPhaseRun("plan-row", function () {
    var row = window.__DETAILS__.plan_row;
    if (row) OUT.planRow = sessionRow(row, row.now || 1782122600);
  });
  // The Plans view (CR.plans) loads its rows by fetch, so this phase is async:
  // a stub answers /api/plans and /api/plan, the list renders, and a row click
  // expands the inline preview. The marker prints once it settles.
  __rsPlansPhase(OUT).then(function () {
    return __rsSearchPhase(OUT);
  }).catch(function (e) {
    // A bundle that threw at load never registered the search nav target (or
    // the plans view); the driver must still print its marker so the
    // non-vacuous load-throw test can read the load error.
    __rsPush(__rsPhase, "UNCAUGHT " + String(e && e.stack || e));
  }).then(function () {
    __rsPhase = "done";
    console.log("===RENDER_SMOKE===" + JSON.stringify(OUT));
  });
}
function __rsTick() { return new Promise(function (r) { __nodeST(r, 0); }); }
function __rsSearchPhase(OUT) {
  var all = window.__DETAILS__.search_all;
  var obs = OUT.search = { requests: [] };
  var realFetch = globalThis.fetch;
  var draftMode = false;
  var ioCb = null;
  var RealIO = window.IntersectionObserver;
  window.IntersectionObserver = function (cb) {
    ioCb = cb;
    return { observe: function () {}, disconnect: function () {}, unobserve: function () {} };
  };
  function answer(payload, indexState) {
    return Promise.resolve({ok: true, status: 200,
      headers: { get: function (k) {
        return k === 'X-Search-Index' ? (indexState || null) : null;
      } },
      json: function () { return Promise.resolve(payload); }});
  }
  globalThis.fetch = function (url) {
    url = String(url);
    if (url.indexOf('/api/search/all?') === 0) {
      obs.requests.push(url);
      var m = /[?&]type=([^&]*)/.exec(url);
      var type = m ? decodeURIComponent(m[1]) : '';
      var hits = type ? all.hits.filter(function (h) { return h.type === type; }) : all.hits.slice();
      if (draftMode) {
        return answer({q: 'plan', total: 5, counts: all.counts,
          hits: hits.slice(0, 4), truncated: true}, 'scan:incomplete');
      }
      return answer({q: 'plan', total: hits.length, counts: all.counts,
        hits: hits, truncated: false}, 'used');
    }
    return realFetch.apply(this, arguments);
  };
  var opened = [];
  var offSession = UI.nav.on('session', function (args) { opened.push(['session', args]); });
  var offPlans = UI.nav.on('plans', function (args) { opened.push(['plans', args]); });
  var offConfig = UI.nav.on('config', function (args) { opened.push(['config', args]); });
  function restore() {
    if (typeof offSession === 'function') offSession();
    if (typeof offPlans === 'function') offPlans();
    if (typeof offConfig === 'function') offConfig();
    globalThis.fetch = realFetch;
    window.IntersectionObserver = RealIO;
  }
  __rsPhase = 'search';
  UI.nav.open('search', {q: 'plan'});
  return __rsTick().then(__rsTick).then(__rsTick).then(function () {
    var host = document.getElementById('search-root');
    obs.visible = host ? host.hidden === false : null;
    obs.rows = __rsAll(host, '.ext-search-hit').length;
    obs.badges = __rsAll(host, '.ext-search-badge').map(function (n) { return __rsRaw(n); });
    obs.marks = __rsAll(host, '.ext-search-mark').length;
    obs.markTexts = __rsAll(host, '.ext-search-mark').map(function (n) { return __rsRaw(n); });
    obs.links = __rsAll(host, '.ext-search-hit-link').length;
    obs.chips = __rsAll(host, '.ext-search-chip').map(function (n) { return __rsRaw(n); });
    obs.status = __rsRaw(__rsQ(host, '.ext-search-status'));
    obs.hasSnippet = __rsAll(host, '.ext-search-snippet').length;
    obs.xssImgs = __rsAll(host, '.ext-search-hit img').length;
    obs.xssText = __rsAll(host, '.ext-search-snippet').map(function (n) { return __rsRaw(n); }).join(' ');
    obs.sentinelInScroll = !!__rsQ(host, '.ext-search-sentinel');
    // Escape closes the one shared modal layer (and hides the adopted host).
    document.dispatchEvent({type: 'keydown', key: 'Escape', keyCode: 27,
      preventDefault: function () {}});
    obs.escapeHidden = host ? host.hidden === true : null;
    obs.escapeFront = UI.modals.front() == null;
    UI.nav.open('search', {q: 'plan'});
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    // run(true) clears the counts while the new query is in flight, so the
    // type chips only exist again once the result has rendered.
    var host = document.getElementById('search-root');
    var chips = __rsAll(host, '.ext-search-chip');
    for (var i = 0; i < chips.length; i++) {
      if (chips[i].getAttribute('data-type') === 'plan') chips[i].click();
    }
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    var host = document.getElementById('search-root');
    obs.filteredRows = __rsAll(host, '.ext-search-hit').length;
    obs.filteredBadges = __rsAll(host, '.ext-search-badge').map(function (n) { return __rsRaw(n); });
    obs.filteredStatus = __rsRaw(__rsQ(host, '.ext-search-status'));
    var link = __rsQ(host, '.ext-search-hit-link');
    if (link) link.click();
    obs.opened = opened.slice();
    obs.hiddenAfterOpen = host ? host.hidden === true : null;
  }).then(function () {
    // A whitespace-only query is trimmed to the empty-query state.
    UI.nav.open('search', {q: '  '});
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    var host = document.getElementById('search-root');
    obs.blankStatus = __rsRaw(__rsQ(host, '.ext-search-status'));
    // A load-more page must use the SUBMITTED query, not the draft in the box.
    draftMode = true;
    UI.nav.open('search', {q: 'plan'});
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    var host = document.getElementById('search-root');
    var input = __rsQ(host, '.ext-search-input');
    input.value = 'zzz';
    input.dispatchEvent({type: 'input', target: input});
    if (ioCb) ioCb([{isIntersecting: true}]);
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    obs.draftUrl = obs.requests[obs.requests.length - 1] || '';
    var host = document.getElementById('search-root');
    obs.draftRows = __rsAll(host, '.ext-search-hit').length;
    obs.draftStatus = __rsRaw(__rsQ(host, '.ext-search-status'));
    restore();
  }).catch(function (e) {
    restore();
    __rsPush('search', 'UNCAUGHT ' + String(e && e.stack || e));
  });
}
function __rsPlansPhase(OUT) {
  var page = window.__DETAILS__.plans_page, one = window.__DETAILS__.plans_one;
  var artsPage = window.__DETAILS__.artifacts_page, totals = window.__DETAILS__.totals;
  var obs = OUT.plansView = { requests: [] };
  __rsPhase = "plans";
  var slot = null;
  try {
    var realFetch = globalThis.fetch;
    var answer = function (j) {
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(j); }});
    };
    globalThis.fetch = function (url) {
      url = String(url);
      obs.requests.push(url);
      if (url.indexOf("/api/plans/counts") === 0) return answer(totals);
      if (url.indexOf("/api/plans") === 0) return answer(page);
      if (url.indexOf("/api/artifacts") === 0) return answer(artsPage);
      if (url.indexOf("/api/plan?") === 0) return answer(one);
      return realFetch.apply(this, arguments);
    };
    var handlers = {};
    var ctx = {
      on: function (name, fn) { (handlers[name] = handlers[name] || []).push(fn); return function () {}; },
      emit: function () {}, go: function () {}, toast: function () {}, dialog: function () {}
    };
    slot = document.createElement("div");
    document.body.appendChild(slot);
    window.CR.plans.mount(slot, ctx);
    (handlers["view:changed"] || []).forEach(function (fn) { fn({view: "plans"}); });
    window.CR.plans.load(true);
  } catch (e) {
    __rsPush("plans", "UNCAUGHT " + String(e && e.stack || e));
    return Promise.resolve();
  }
  return __rsTick().then(__rsTick).then(__rsTick).then(function () {
    __rsPhase = "plans";
    obs.rows = __rsAll(slot, ".cr-plans-row").length;
    obs.tabLabels = __rsAll(slot, ".ui-seg__label").map(function (n) { return __rsRaw(n); });
    obs.list = __rsVisible(__rsQ(slot, ".cr-plans-list"));
    obs.chips = __rsVisible(__rsQ(slot, ".cr-plans-chips"));
    obs.rowStatus = __rsRaw(__rsQ(slot, ".cr-plans-row .planchip"));
    var row = __rsQ(slot, ".cr-plans-row");
    if (row) row.click();
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    __rsPhase = "plans";
    var preview = __rsQ(slot, ".cr-plans-preview");
    obs.previewHidden = preview ? !!preview.hidden : null;
    obs.previewBody = __rsRaw(__rsQ(slot, ".cr-plans-preview-body"));
    obs.previewArtifacts = __rsVisible(__rsQ(slot, ".cr-plans-preview .plan-arts"));
    obs.previewCopy = __rsAll(slot, ".cr-plans-preview .plan-art-copy").length;
    obs.previewOpen = __rsAll(slot, ".cr-plans-open-session").length;
    obs.previewResume = __rsRaw(__rsQ(slot, ".cr-plans-preview-actions"));
    obs.visible = __rsVisibleSep(slot);
    // The second tab is a second instance of the same index, over /api/artifacts.
    window.CR.plans.showTab("artifacts");
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    __rsPhase = "plans";
    var artPanel = null;
    var panels = __rsAll(slot, ".cr-plans-panel");
    for (var i = 0; i < panels.length; i++) {
      if (panels[i].getAttribute("data-tab") === "artifacts") artPanel = panels[i];
    }
    obs.artPanelVisible = artPanel ? artPanel.hidden === false : null;
    obs.artRows = artPanel ? __rsAll(artPanel, ".cr-plans-row").length : 0;
    obs.artList = artPanel ? __rsVisible(__rsQ(artPanel, ".cr-plans-list")) : "";
    obs.artFilter = __rsVisible(__rsQ(slot, ".cr-plans-filterhost"));
    var artSearch = __rsQ(slot, ".cr-plans-filterhost .cr-plans-search");
    obs.artFilterPlaceholder = artSearch ? artSearch.getAttribute("placeholder") : "";
    var artRow = artPanel ? __rsQ(artPanel, ".cr-plans-row") : null;
    if (artRow) artRow.click();
  }).then(__rsTick).then(__rsTick).then(function () {
    __rsPhase = "plans";
    obs.artPreview = __rsVisible(__rsQ(slot, ".cr-plans-panel[data-tab='artifacts'] .cr-plans-preview"));
    obs.artPreviewLinks = __rsAll(slot, ".cr-plans-panel[data-tab='artifacts'] .plan-art-title").length;
    obs.artPreviewCopy = __rsAll(slot, ".cr-plans-panel[data-tab='artifacts'] .plan-art-copy").length;
    obs.artPreviewOpen = __rsAll(slot, ".cr-plans-panel[data-tab='artifacts'] .cr-plans-open-session").length;
    obs.artVisible = __rsVisibleSep(slot);
    // A typed search hit opens the list filtered to that hit's title.
    window.CR.plans.showTab('plans', {q: 'x'});
  }).then(__rsTick).then(__rsTick).then(__rsTick).then(function () {
    __rsPhase = "plans";
    var search = __rsQ(slot, '.cr-plans-filterhost .cr-plans-search');
    obs.filteredQ = search ? search.value : null;
    obs.filteredRequest = (obs.requests || []).filter(function (u) {
      return u.indexOf('/api/plans?') === 0;
    }).pop() || '';
  }).catch(function (e) {
    __rsPush("plans", "UNCAUGHT " + String(e && e.stack || e));
  });
}
__nodeST(function () {
  try { __rsDriver(); } catch (e) {
    console.log("===RENDER_SMOKE===" + JSON.stringify({
      fatal: String(e && e.stack || e), errors: __rsErrs,
      load: {sentinel: false, threw: __rsLoadThrew}
    }));
  }
}, 0);
"""


def _run_smoke(web_dir, details, dark, mutate=None, inject_label=False, timeout=45):
    """Run the assembled bundle in node; return the driver's observation dict."""
    bundle = _bundle_from(_build_page(web_dir))
    help_manifest, help_state = _help_fixture()
    if mutate is not None:
        bundle = mutate(bundle)
    # End-of-bundle sentinel: appended after every ext_*.js, so any load-time
    # throw (including one in the last ext file) leaves it unset.
    bundle = bundle + "\n;window.__RENDER_SMOKE_BUNDLE_DONE__ = true;\n"
    shim = _read(os.path.join(_FIX, "dom_shim.js"))
    pre = (
        "var __nodeST = globalThis.setTimeout;\n"
        "globalThis.__DARK__ = %s;\n"
        "globalThis.__DETAILS__ = %s;\n"
        "globalThis.__STATIC_BODY__ = %s;\n"
        "globalThis.__INJECT_LABEL__ = %s;\n"
        "globalThis.__HELP_MANIFEST__ = %s;\n"
        "globalThis.__HELP_STATE__ = %s;\n"
        "globalThis.__CONTROLS__ = %s;\n"
    ) % (
        "true" if dark else "false",
        json.dumps(details),
        json.dumps(_static_body(web_dir)),
        "true" if inject_label else "false",
        json.dumps(help_manifest),
        json.dumps(help_state),
        json.dumps(_controls_fixture()),
    )
    theme_boot = (
        "try { document.documentElement.setAttribute('data-theme', %s); "
        "localStorage.setItem('tracker.theme', %s); } catch (e) {}\n"
    ) % ("'dark'" if dark else "'light'", "'dark'" if dark else "'light'")
    script = pre + shim + "\n" + theme_boot + _DRIVER + "\n" + bundle + "\n"
    with tempfile.TemporaryDirectory(prefix="render-smoke-js-") as d:
        path = os.path.join(d, "smoke.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError("node exited %d\nstdout:\n%s\nstderr:\n%s" %
                             (proc.returncode, proc.stdout[-4000:], proc.stderr[-4000:]))
    marker = "===RENDER_SMOKE==="
    idx = proc.stdout.find(marker)
    if idx < 0:
        raise AssertionError("driver marker missing\nstdout:\n%s\nstderr:\n%s" %
                             (proc.stdout[-4000:], proc.stderr[-4000:]))
    return json.loads(proc.stdout[idx + len(marker):].strip().splitlines()[0])


def _mutate_load(bundle):
    return "throw new Error('render-smoke injected load failure');\n" + bundle


def _mutate_render(bundle):
    target = "renderFiles(ui.panels.files, session, ui);"
    if target not in bundle:
        raise AssertionError("mutation target not found: " + target)
    bundle = bundle.replace(
        target, "throw new Error('render-smoke injected panel failure'); " + target, 1)
    target2 = "applyProgressView(node, pView)"
    if target2 not in bundle:
        raise AssertionError("mutation target not found: " + target2)
    bundle = bundle.replace(target2, "(function () {})()", 1)
    # The fixed tree also calls applyProgressView from renderHeartbeat; the
    # pre-fix tree has only the direct call above. Mutate whichever exist.
    target3 = "applyProgressView(wrap.parentNode, view)"
    if target3 in bundle:
        bundle = bundle.replace(target3, "(function () {})()", 1)
    return bundle


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class TestRenderSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.details = _fixture_details()
        cls.web_dir = os.environ.get("BOB_RENDER_SMOKE_WEB_DIR") or page._WEB
        cls.obs = {}
        for theme in ("light", "dark"):
            cls.obs[theme] = _run_smoke(cls.web_dir, cls.details, theme == "dark")

    def _phases(self, obs, provider):
        return ("mount:" + provider, "heartbeat:" + provider,
                "spine:" + provider, "classic:" + provider)

    def _assert_no_errors(self, obs, phases):
        for phase in phases:
            errs = obs.get("errors", {}).get(phase, [])
            self.assertEqual(errs, [], "%s reported:\n%s" % (phase, "\n".join(errs)))

    def test_load_completes_every_ext_file_without_errors(self):
        # The sentinel is defined by the LAST ext_*.js file (ext_vt.js). A
        # load-time throw in any earlier file leaves it undefined.
        for theme, obs in self.obs.items():
            self.assertNotIn("fatal", obs, "%s: driver fatal: %s" % (theme, obs.get("fatal")))
            self.assertTrue(obs["load"]["sentinel"], "%s: the assembled bundle did not finish executing" % theme)
            self.assertTrue(obs["load"]["extVt"], "%s: ext_vt.js (last ext JS) did not execute" % theme)
            self.assertFalse(obs["load"]["threw"], "%s: bundle threw at load" % theme)
            self._assert_no_errors(obs, ("load",))

    def test_control_room_renders_fixture_panels(self):
        for theme, obs in self.obs.items():
            for provider in ("claude", "auggie"):
                self._assert_no_errors(obs, self._phases(obs, provider))
                cr = obs["providers"][provider]["cr"]
                for setting in ("heartbeat", "spine"):
                    self.assertIn(setting, cr, "%s/%s: %s render never completed" % (theme, provider, setting))
                    view = cr[setting]
                    self.assertGreater(view["timelineRows"], 0,
                                       "%s/%s/%s: timeline rendered no rows" % (theme, provider, setting))
                    self.assertIn("feature.py", view["files"],
                                  "%s/%s/%s: files panel empty" % (theme, provider, setting))
                    self.assertIn("pytest", view["commands"],
                                  "%s/%s/%s: commands panel empty" % (theme, provider, setting))
                    self.assertTrue(view["agents"].strip(),
                                    "%s/%s/%s: agents panel empty" % (theme, provider, setting))
                    self.assertIn("Goal", view["summary"],
                                  "%s/%s/%s: summary panel empty" % (theme, provider, setting))
                    self.assertIn("So far", view["summary"])
                if provider == "claude":
                    self.assertIn("Remember the fixture note", cr["heartbeat"]["plan"])
                    # Plan for review panel: the full block body, the
                    # server-owned status label, the awaiting tint and the
                    # shared Resume split.
                    ap = cr["heartbeat"]
                    self.assertIn("Demo plan", ap["agentplan"])
                    self.assertIn("read the plan", ap["agentplan"])
                    self.assertNotIn("# Demo plan", ap["agentplan"])
                    self.assertNotIn("- read the plan", ap["agentplan"])
                    self.assertIn(_PLAN_STATUS_LABEL, ap["agentplanStatus"])
                    self.assertIn("crd-tint-awaiting", ap["agentplanCls"])
                    self.assertIn("Resume", ap["agentplanResume"])
                    self.assertIn("Artifacts (1)", ap["agentplan"])
                    self.assertIn("Demo artifact", ap["agentplan"])
                else:
                    # A provider with no plan gets an honest empty panel, not
                    # a fabricated status or a Resume control.
                    self.assertIn("No plan for this session", cr["heartbeat"]["agentplan"])
                    self.assertEqual(cr["heartbeat"]["agentplanResume"], "")
                if provider == "claude":
                    hb = cr["heartbeat"]
                    self.assertIn("Explore the repo", hb["agents"])
                    self.assertIn("Which seam should own this?", hb["decisions"])
                    self.assertIn("#7", hb["prs"])
                    self.assertIn("pull/7", hb["links"])
                else:
                    self.assertIn("pull/9", cr["heartbeat"]["links"])

    def test_p2_layout_places_every_region(self):
        """Final layout: a full-width band (agent-map + stat chips) above two
        EQUAL columns; the session overview lives INLINE on the title row in the
        header (not a standalone band row); the left column leads with the
        collapsed heartbeat, then State, then Evidence; the right column is
        narration (Now) -> CONVERSATION label -> timeline; Images sit inside
        Evidence; there is no segmented rail control."""
        for theme, obs in self.obs.items():
            for provider in ("claude", "auggie"):
                p2 = obs["providers"][provider]["cr"]["heartbeat"]["p2"]
                self.assertTrue(p2["headerHasRow1Actions"], "%s/%s: header lost row1-actions" % (theme, provider))
                self.assertTrue(p2["headerHasGoal"], "%s/%s: header lost the title" % (theme, provider))
                self.assertFalse(p2["headerHasStatchips"], "%s/%s: stat chips still in header" % (theme, provider))
                # The overview is now INSIDE the header's title row, no longer a
                # standalone band row.
                self.assertTrue(p2["headerHasGoalline"], "%s/%s: overview not in the header" % (theme, provider))
                self.assertTrue(p2["titleRowHasGoalline"], "%s/%s: overview not on the title row" % (theme, provider))
                self.assertFalse(p2["headerHasIdRow3"], "%s/%s: agent-map row still in header" % (theme, provider))
                # The full-width band carries ONLY the agent-map row + stat chips.
                self.assertFalse(p2["bandHasGoalline"], "%s/%s: band still has a standalone overview row" % (theme, provider))
                self.assertTrue(p2["bandHasStatchips"], "%s/%s: band missing stat chips" % (theme, provider))
                self.assertTrue(p2["bandHasIdRow3"], "%s/%s: band missing the agent-map row" % (theme, provider))
                self.assertTrue(p2["bandBeforeColumns"], "%s/%s: the band must sit ABOVE both columns" % (theme, provider))
                # Title row: the title precedes the inline overview.
                torder = p2["titleRowOrder"]
                self.assertLess(torder["goal"], torder["overview"],
                                "%s/%s: the overview must follow the title on the title row, got %r"
                                % (theme, provider, torder))
                # The heartbeat is NOT in the band; it leads the left column,
                # above the progress spine, above State, above Evidence.
                self.assertFalse(p2["bandHasHeartbeat"], "%s/%s: heartbeat still in the band" % (theme, provider))
                self.assertTrue(p2["sideHasHeartbeat"], "%s/%s: heartbeat not in the left column" % (theme, provider))
                self.assertFalse(p2["bandHasSpine"], "%s/%s: the progress spine is still in the band" % (theme, provider))
                sorder = p2["sideChildOrder"]
                self.assertLess(sorder["hb"], sorder["spine"],
                                "%s/%s: the heartbeat must sit above the progress spine, got %r" % (theme, provider, sorder))
                self.assertLess(sorder["spine"], sorder["state"],
                                "%s/%s: the progress spine must sit above STATE, got %r" % (theme, provider, sorder))
                self.assertLess(sorder["state"], sorder["evidence"],
                                "%s/%s: State must sit above Evidence, got %r" % (theme, provider, sorder))
                # Right column: narration -> CONVERSATION label -> timeline.
                self.assertTrue(p2["convoHasNow"], "%s/%s: convo missing Now card" % (theme, provider))
                self.assertTrue(p2["convoHasTimeline"], "%s/%s: convo missing timeline" % (theme, provider))
                order = p2["convoChildOrder"]
                self.assertLess(order["now"], order["eyebrow"],
                                "%s/%s: narration must sit ABOVE the Conversation label, got %r" % (theme, provider, order))
                self.assertLess(order["eyebrow"], order["body"],
                                "%s/%s: Conversation label must sit above the timeline, got %r" % (theme, provider, order))
                # Left column: State then Evidence, both always present.
                self.assertTrue(p2["sideHasState"], "%s/%s: side column missing State" % (theme, provider))
                self.assertTrue(p2["sideHasEvidence"], "%s/%s: side column missing Evidence" % (theme, provider))
                # No segmented control; Images live inside Evidence.
                self.assertEqual(p2["railSegItems"], 0, "%s/%s: a segmented rail control is still present" % (theme, provider))
                self.assertTrue(p2["imagesInEvidence"], "%s/%s: images not inside Evidence" % (theme, provider))
                self.assertTrue(p2["domOrderConvoThenSide"], "%s/%s: DOM order not convo-then-side" % (theme, provider))
                self.assertFalse(p2["hasColState"], "%s/%s: .crd-col-state still present" % (theme, provider))
                self.assertFalse(p2["hasColEvidence"], "%s/%s: .crd-col-evidence still present" % (theme, provider))
                if provider == "auggie":
                    self.assertTrue(p2["imagesCardHidden"], "%s/auggie: Images card should be omitted (hidden)" % theme)
                else:
                    self.assertFalse(p2["imagesCardHidden"], "%s/claude: Images card should be shown" % theme)

    def test_every_detail_control_still_renders(self):
        """The control-inventory self-check: every control in the committed fixture
        (tests/fixtures/cr_detail_controls.json, generated from the base commit)
        still renders AND, when the fixture carries its data, is actually visible
        (no `[hidden]` ancestor). Each entry is tagged "always" or with the session
        field that makes it appear; the Claude fixture carries the optional parts,
        the Auggie fixture does not. The only allowed absence is `.cr-back` (the
        board top bar, asserted gone separately)."""
        entries = _controls_fixture()
        # The fields the extended Claude fixture carries (see _fixture_details).
        # A conditional entry whose tag is NOT in this set is documented but not
        # asserted (its data is genuinely hard to fabricate deterministically).
        claude_fields = {
            "cost", "artifacts", "images", "continued_from", "prs", "links", "plan",
            "notes", "decisions", "mcp", "agents_bg", "shells", "commands", "files",
            "run",
        }
        # Cards that hide themselves when their data is absent: a count-only
        # check passes while the card is `hidden`, so require real visibility.
        # The fork card is checked only for Claude (its fixture carries the
        # continued_from lineage); the Images card only appears for Claude too.
        always_visible = {".crd-forkcard", ".crd-imagescard"}
        for theme, obs in self.obs.items():
            for provider in ("claude", "auggie"):
                controls = obs["providers"][provider]["cr"]["controls"]
                missing, hidden = [], []
                for e in entries:
                    sel, tag = e["selector"], e["tag"]
                    must = tag == "always" or (provider == "claude" and tag in claude_fields)
                    if not must:
                        continue
                    rec = controls.get(sel) or {}
                    if rec.get("n", 0) < 1:
                        missing.append(sel)
                        continue
                    need_visible = (
                        provider == "claude" and
                        (sel in always_visible or tag != "always"))
                    if need_visible and not rec.get("visible"):
                        hidden.append(sel)
                self.assertEqual(
                    missing, [],
                    "%s/%s: controls missing from the detail view:\n  " % (theme, provider) +
                    "\n  ".join(missing))
                self.assertEqual(
                    hidden, [],
                    "%s/%s: controls present but hidden (a [hidden] ancestor):\n  " %
                    (theme, provider) + "\n  ".join(hidden))

    def test_three_moved_detail_controls_are_wired(self):
        """M3: the agents pill, the overview toggle and the plans reveal must
        actually DO something, not merely exist in the skeleton. Each was a
        mutation in the review that left the old count-only test green."""
        for theme, obs in self.obs.items():
            clicks = obs["providers"]["claude"]["cr"].get("clicks")
            self.assertIsNotNone(clicks, "%s: no click capture" % theme)
            self.assertTrue(clicks["pillVisible"], "%s: the agents pill is hidden" % theme)
            self.assertTrue(
                clicks["agentsBeforeCollapsed"],
                "%s: the agents panel should start collapsed" % theme)
            self.assertFalse(
                clicks["agentsAfterCollapsed"],
                "%s: clicking the agents pill must expand the agents panel" % theme)
            self.assertTrue(
                clicks["goalOpen"],
                "%s: clicking the overview must open it (crd-goal-open)" % theme)
            self.assertTrue(
                clicks["revealScrolled"],
                "%s: the plans reveal must scroll the agent-plan panel into view" % theme)

    def test_classic_renders_fixture_panels(self):
        for theme, obs in self.obs.items():
            for provider in ("claude", "auggie"):
                self._assert_no_errors(obs, ("classic:" + provider,))
                c = obs["providers"][provider]["classic"]
                self.assertTrue(c["htitle"].strip(), "%s/%s: no title" % (theme, provider))
                self.assertIn("feature.py", c["files"], "%s/%s: files empty" % (theme, provider))
                self.assertIn("pytest", c["cmds"], "%s/%s: commands empty" % (theme, provider))
                self.assertIn("Session summary", c["summary"], "%s/%s: summary empty" % (theme, provider))
                if provider == "claude":
                    self.assertIn("Done. The feature is implemented", c["narr"])
                    self.assertIn("Implement feature", c["todos"])
                    self.assertIn("Explore the repo", c["agents"])
                    self.assertIn("Which seam should own this?", c["decisions"])
                    self.assertIn("#7", c["prs"])
                    self.assertIn("pull/7", c["links"])
                    # Plan card: full BLOCK markdown (no literal #/- markers),
                    # server-owned status label, the shared Resume split, and
                    # full-width placement above the columns while awaiting.
                    self.assertIn("Demo plan", c["planbody"])
                    self.assertIn("read the plan", c["planbody"])
                    self.assertNotIn("# Demo plan", c["planbody"])
                    self.assertNotIn("- read the plan", c["planbody"])
                    self.assertEqual(c["planst"], _PLAN_STATUS_LABEL)
                    self.assertIn("Resume", c["planres"])
                    self.assertEqual(c["plancard"]["display"], "")
                    self.assertIn("span2", c["plancard"]["cls"])
                    self.assertEqual(c["plancard"]["parent"], "body")
                    self.assertEqual(c["plancard"]["prev"], "ext_vt")
                    # The shared artifacts section sits under the plan body.
                    self.assertIn("Artifacts (1)", c["planarts"])
                    self.assertIn("Demo artifact", c["planarts"])
                else:
                    self.assertIn("Implemented the feature", c["narr"])
                    self.assertIn("Write feature", c["todos"])
                    self.assertIn("pull/9", c["prs"])
                    self.assertIn("pull/9", c["links"])
                    # A provider with no plan gets no card and no Resume split.
                    self.assertEqual(c["plancard"]["display"], "none")
                    self.assertEqual(c["planres"], "")

    def test_plan_row_badge_uses_inline_svg_and_unread_dot(self):
        for theme, obs in self.obs.items():
            row = obs.get("planRow") or ""
            self.assertIn("planbadge awaiting", row, "%s: rail badge missing" % theme)
            self.assertIn("<svg", row, "%s: badge must be an inline SVG, not an emoji" % theme)
            self.assertIn('class="dot ui-dot"', row, "%s: unread dot missing" % theme)

    def test_plans_view_renders_rows_and_preview(self):
        for theme, obs in self.obs.items():
            self._assert_no_errors(obs, ("plans",))
            pv = obs.get("plansView") or {}
            self.assertEqual(pv.get("rows"), 1, "%s: Plans view rendered no row" % theme)
            self.assertIn("Demo plan", pv.get("list", ""), "%s: Plans row empty" % theme)
            self.assertEqual(pv.get("rowStatus"), _PLAN_STATUS_LABEL)
            self.assertIn("Awaiting 1", pv.get("chips", ""), "%s: status chips empty" % theme)
            self.assertEqual(pv.get("tabLabels"), ["Plans 1", "Artifacts 1"],
                             "%s: tab labels do not read the route totals" % theme)
            # A row click expands the full block body with Open session + Resume,
            # and the shared artifacts section underneath.
            self.assertIs(pv.get("previewHidden"), False, "%s: row preview did not open" % theme)
            self.assertIn("read the plan", pv.get("previewBody", ""), "%s: preview body empty" % theme)
            self.assertNotIn("# Demo plan", pv.get("previewBody", ""))
            self.assertIn("Artifacts (1)", pv.get("previewArtifacts", ""),
                          "%s: preview has no artifacts section" % theme)
            self.assertEqual(pv.get("previewCopy"), 1, "%s: no Copy-link button" % theme)
            self.assertEqual(pv.get("previewOpen"), 1, "%s: no Open session button" % theme)
            self.assertIn("Resume", pv.get("previewResume", ""), "%s: no Resume split" % theme)

    def test_artifacts_tab_renders_rows_and_preview(self):
        for theme, obs in self.obs.items():
            self._assert_no_errors(obs, ("plans",))
            pv = obs.get("plansView") or {}
            self.assertIs(pv.get("artPanelVisible"), True, "%s: artifacts tab did not show" % theme)
            self.assertEqual(pv.get("artRows"), 1, "%s: no Artifacts row" % theme)
            self.assertIn("Demo plan session", pv.get("artList", ""), "%s: row empty" % theme)
            self.assertEqual(pv.get("artFilterPlaceholder"), "Search artifacts…",
                             "%s: artifacts filter bar missing" % theme)
            self.assertIn("Artifacts (1)", pv.get("artPreview", ""),
                          "%s: artifacts preview has no list" % theme)
            self.assertIn("Demo artifact", pv.get("artPreview", ""))
            self.assertEqual(pv.get("artPreviewLinks"), 1, "%s: no Open link" % theme)
            self.assertEqual(pv.get("artPreviewCopy"), 1, "%s: no Copy-link button" % theme)
            self.assertEqual(pv.get("artPreviewOpen"), 1, "%s: no Open session button" % theme)
            # showTab(tab, {q}) mirrors the query into the search box and
            # reloads the list with it.
            self.assertEqual(pv.get("filteredQ"), "x", "%s: search box not set" % theme)
            self.assertIn("q=x", pv.get("filteredRequest", ""),
                          "%s: filtered list did not reload" % theme)

    def test_shared_search_page_renders_types_marks_and_filters(self):
        for theme, obs in self.obs.items():
            self._assert_no_errors(obs, ("search",))
            s = obs.get("search") or {}
            self.assertIs(s.get("visible"), True, "%s: search page did not open" % theme)
            self.assertEqual(s.get("rows"), 5, "%s: mixed results missing" % theme)
            self.assertEqual(s.get("links"), 5, "%s: hit links missing" % theme)
            self.assertGreater(s.get("marks", 0), 0, "%s: no highlighted marks" % theme)
            self.assertIn("plan", s.get("markTexts") or [],
                          "%s: code-point mark split an astral character" % theme)
            self.assertNotIn(" pla", s.get("markTexts") or [],
                             "%s: mark used UTF-16 offsets" % theme)
            self.assertEqual(s.get("hasSnippet"), 5, "%s: snippets missing" % theme)
            self.assertEqual(sorted(s.get("badges") or []),
                             ["Artifacts", "Plans", "Prompts", "Sessions", "Sessions"],
                             "%s: type badges are not one per type" % theme)
            self.assertIn("All (5)", s.get("chips") or [], "%s: All count missing" % theme)
            self.assertIn("Plans (1)", s.get("chips") or [], "%s: type counts missing" % theme)
            self.assertIn("5 results", s.get("status", ""), "%s: result count missing" % theme)
            # The XSS fixture is text, never an element.
            self.assertEqual(s.get("xssImgs"), 0, "%s: snippet HTML was parsed" % theme)
            self.assertIn("<img src=x onerror=alert(1)>", s.get("xssText", ""),
                          "%s: snippet text missing" % theme)
            # The sentinel lives inside the scroll host.
            self.assertIs(s.get("sentinelInScroll"), True,
                          "%s: sentinel is outside the scroll host" % theme)
            # Escape closes the shared modal layer and hides the host.
            self.assertIs(s.get("escapeHidden"), True, "%s: Escape did not hide the page" % theme)
            self.assertIs(s.get("escapeFront"), True, "%s: Escape left a modal layer" % theme)
            self.assertEqual(s.get("blankStatus"), "Type a search above.",
                             "%s: whitespace query was not trimmed" % theme)
            # The Plans chip filters hits (counts stay the full set).
            self.assertEqual(s.get("filteredRows"), 1, "%s: type filter did not narrow" % theme)
            self.assertEqual(s.get("filteredBadges"), ["Plans"], "%s: filter badge wrong" % theme)
            self.assertIn("1 result in Plans", s.get("filteredStatus", ""),
                          "%s: filtered status wrong" % theme)
            # A hit opens through the existing nav handler, and the page closes.
            self.assertEqual(s.get("opened"), [["plans", {"tab": "plans", "q": "Demo plan"}]],
                             "%s: hit did not use the plans nav handler" % theme)
            self.assertIs(s.get("hiddenAfterOpen"), True, "%s: search page stayed open" % theme)
            self.assertTrue(any("q=plan" in u for u in s.get("requests") or []),
                            "%s: query was not sent to /api/search/all" % theme)
            # The box is a draft: a load-more after typing still pages the
            # submitted query at the raw offset.
            self.assertIn("q=plan", s.get("draftUrl", ""),
                          "%s: load-more lost the submitted query" % theme)
            self.assertIn("offset=4", s.get("draftUrl", ""),
                          "%s: load-more used the wrong offset" % theme)
            self.assertNotIn("zzz", s.get("draftUrl", ""),
                             "%s: load-more used the unsubmitted draft" % theme)
            # A repeated page is deduped (the offset still advances), and the
            # index's scan:incomplete header surfaces the refine line.
            self.assertEqual(s.get("draftRows"), 4,
                             "%s: a repeated page duplicated rows" % theme)
            self.assertIn("More results — refine your search.", s.get("draftStatus", ""),
                          "%s: index truncation was not surfaced" % theme)

    def test_search_page_scrolls_to_its_last_item_at_every_breakpoint(self):
        # The page is the scroll container (so the last row is reachable) and
        # the phone/tablet tiers keep it bounded rather than clipping it.
        css = _read(os.path.join(_ROOT, "bob", "web", "ext_search.css"))
        self.assertIn("overflow-y: auto", css)
        self.assertIn(".ext-search-sentinel", css)
        self.assertIn("@media (max-width: 900px)", css)
        self.assertIn("@media (max-width: 600px)", css)

    def test_plan_surfaces_leak_no_internal_label(self):
        # The three plan surfaces show the server's label text, never a raw
        # status key, an unfilled value or a hidden aria/tooltip label.
        for theme, obs in self.obs.items():
            surfaces = {
                "classic card": obs["providers"]["claude"]["classic"].get("planVisible", ""),
                "control-room panel": obs["providers"]["claude"]["cr"]["heartbeat"].get("agentplanVisible", ""),
                "Plans view": (obs.get("plansView") or {}).get("visible", ""),
                "Artifacts tab": (obs.get("plansView") or {}).get("artVisible", ""),
            }
            for name, text in surfaces.items():
                self.assertTrue(text.strip(), "%s: %s rendered no visible text" % (theme, name))
                if name != "Artifacts tab":
                    self.assertIn(_PLAN_STATUS_LABEL, text, "%s: %s has no status label" % (theme, name))
                for leak in _PLAN_LEAKS:
                    self.assertNotIn(leak, text, "%s: %r is visible in the %s" % (theme, leak, name))
                self.assertIsNone(_RAW_STATUS.search(text),
                                  "%s: a raw status key is visible in the %s: %r" % (theme, name, text[:400]))

    def test_progress_view_shows_exactly_one_panel(self):
        for theme, obs in self.obs.items():
            for provider in ("claude", "auggie"):
                cr = obs["providers"][provider]["cr"]
                self.assertIn("heartbeat", cr,
                              "%s/%s: Control Room render never completed" % (theme, provider))
                self.assertIn("spine", cr,
                              "%s/%s: spine-setting render never completed" % (theme, provider))
                hb, sp = cr["heartbeat"], cr["spine"]
                self.assertIs(hb["hbHidden"], False, "%s/%s: heartbeat hidden in heartbeat view" % (theme, provider))
                self.assertIs(hb["spineHidden"], True, "%s/%s: spine also visible in heartbeat view" % (theme, provider))
                self.assertIs(sp["hbHidden"], True, "%s/%s: heartbeat also visible in spine view" % (theme, provider))
                self.assertIs(sp["spineHidden"], False, "%s/%s: spine hidden in spine view" % (theme, provider))
                self.assertTrue(hb["hbText"].strip(), "%s/%s: heartbeat body empty" % (theme, provider))
                self.assertTrue(sp["spineText"].strip() or sp["spineBar"].strip(),
                                "%s/%s: spine body empty" % (theme, provider))

    def test_setup_and_help_view_renders_without_label_leak(self):
        for theme, obs in self.obs.items():
            self._assert_no_errors(obs, ("help",))
            help_view = obs["help"]
            self.assertTrue(help_view["screen"],
                            "%s: Setup and Help rendered no screen" % theme)
            self.assertIn("Learn Bob by setting it up", help_view["title"],
                          "%s: Setup and Help title missing" % theme)
            self.assertGreater(help_view["guides"], 0,
                               "%s: Setup and Help rendered no guides" % theme)
            self.assertTrue(help_view["text"].strip(),
                            "%s: Setup and Help panel is empty" % theme)
            self.assertFalse(help_view["label"],
                             "%s: %r is a visible Setup and Help text node" %
                             (theme, _LABEL))

    def test_models_background_snippet_is_a_collapsed_disclosure(self):
        for theme, obs in self.obs.items():
            self._assert_no_errors(obs, ("models",))
            block = obs["models"]
            self.assertEqual(block["details"], 1, "%s: no background disclosure" % theme)
            self.assertIs(block["collapsed"], True, "%s: disclosure starts open" % theme)
            self.assertIn("Make claude-mix work in the background", block["label"])
            self.assertIn("SHELL LINE", block["code"])
            self.assertEqual(block["steps"], 1, "%s: last-line step missing" % theme)
            self.assertEqual(block["copyInHead"], 1, "%s: Copy is not in the header row" % theme)

    def test_no_raw_context_label_is_a_visible_text_node(self):
        for theme, obs in self.obs.items():
            for provider in ("claude", "auggie"):
                cr_all = obs["providers"][provider]["cr"]
                self.assertIn("heartbeat", cr_all,
                              "%s/%s: Control Room render never completed" % (theme, provider))
                cr = cr_all["heartbeat"]
                classic = obs["providers"][provider]["classic"]
                self.assertFalse(cr["labelInHeader"],
                                 "%s/%s: %r leaked into the CR header: %r" %
                                 (theme, provider, _LABEL, cr["headerText"][-400:]))
                self.assertFalse(cr["bodyLabel"],
                                 "%s/%s: %r is a visible CR text node" % (theme, provider, _LABEL))
                self.assertFalse(classic["labelInHmeta"],
                                 "%s/%s: %r leaked into the classic header: %r" %
                                 (theme, provider, _LABEL, classic["hmeta"][-400:]))
                self.assertFalse(classic["bodyLabel"],
                                 "%s/%s: %r is a visible classic text node" % (theme, provider, _LABEL))


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class TestRenderSmokeIsNonVacuous(unittest.TestCase):
    """Prove the assertions can fail. A smoke test that cannot go red is theatre."""

    @classmethod
    def setUpClass(cls):
        cls.details = _fixture_details()
        cls.web_dir = os.environ.get("BOB_RENDER_SMOKE_WEB_DIR") or page._WEB

    def test_injected_load_throw_is_caught(self):
        obs = _run_smoke(self.web_dir, self.details, False, mutate=_mutate_load)
        self.assertFalse(obs["load"]["sentinel"])
        self.assertTrue(obs["load"]["threw"])
        self.assertTrue(obs["errors"].get("load"),
                        "an injected bundle throw was not reported")

    def test_injected_throw_after_last_ext_file_is_caught(self):
        # The ext_vt sentinel still exists, but the end-of-bundle sentinel must
        # not: this is the "last ext file threw after its exports" case.
        obs = _run_smoke(self.web_dir, self.details, False,
                         mutate=lambda b: b + "\nthrow new Error('render-smoke last-file failure');\n")
        self.assertTrue(obs["load"]["extVt"])
        self.assertFalse(obs["load"]["sentinel"])
        self.assertTrue(obs["errors"].get("load"),
                        "a throw after the last ext file was not reported")

    def test_injected_panel_throw_and_dead_progress_toggle_are_caught(self):
        obs = _run_smoke(self.web_dir, self.details, False, mutate=_mutate_render)
        errs = obs["errors"].get("heartbeat:claude", [])
        self.assertTrue(errs, "an injected renderFiles throw was not reported")
        cr_all = obs["providers"]["claude"]["cr"]
        self.assertIn("heartbeat", cr_all, "Control Room render never completed")
        cr = cr_all["heartbeat"]
        self.assertNotIn("feature.py", cr["files"])
        # applyProgressView was replaced by a no-op: both panels stay visible.
        self.assertEqual(cr["hbHidden"], cr["spineHidden"])

    def test_injected_visible_label_is_caught(self):
        obs = _run_smoke(self.web_dir, self.details, False, inject_label=True)
        cr_all = obs["providers"]["claude"]["cr"]
        self.assertIn("heartbeat", cr_all, "Control Room render never completed")
        self.assertTrue(cr_all["heartbeat"]["labelInHeader"])
        self.assertTrue(obs["providers"]["claude"]["classic"]["labelInHmeta"])


# ---------------------------------------------------------------------------
# Shared page code (plan part 1's script block + part 2's popup helpers).
# These run the ASSEMBLED bundle (shared.js + app.js + every ext_*.js) in node,
# so the real functions are exercised in the scope the page ships them in.
# ---------------------------------------------------------------------------
_PROBE_END = "===SHARED_PROBE==="


def _run_probe(web_dir, body, timeout=60, details=None, *, html=None, mutate=None):
    """Run `body` (async-capable JS) inside the assembled bundle; return its `out`."""
    if html is None:
        html = _build_page(web_dir)
    bundle = _bundle_from(html)
    if mutate is not None:
        bundle = mutate(bundle)
    static_body = re.search(r"</head>\s*<body[^>]*>(.*)</body>", html, re.S).group(1)
    static_body = re.sub(r"<script[^>]*>.*?</script>", "", static_body, flags=re.S)
    help_manifest, help_state = _help_fixture()
    shim = _read(os.path.join(_FIX, "dom_shim.js"))
    pre = (
        "globalThis.__DARK__ = false;\n"
        "globalThis.__DETAILS__ = %s;\n"
        "globalThis.__STATIC_BODY__ = %s;\n"
        "globalThis.__INJECT_LABEL__ = false;\n"
        "globalThis.__HELP_MANIFEST__ = %s;\n"
        "globalThis.__HELP_STATE__ = %s;\n"
        "globalThis.__CONTROLS__ = %s;\n"
    ) % (
        json.dumps(details or {}),
        json.dumps(static_body),
        json.dumps(help_manifest),
        json.dumps(help_state),
        json.dumps(_controls_fixture()),
    )
    tail = (
        "\n;(async function(){\nvar out={};\ntry{\n" + body +
        "\n}catch(e){out.__err=String(e&&e.stack||e);}\n"
        "console.log('" + _PROBE_END + "'+JSON.stringify(out));\n})();\n"
    )
    script = pre + shim + "\n" + bundle + "\n" + tail
    with tempfile.TemporaryDirectory(prefix="render-probe-") as d:
        path = os.path.join(d, "probe.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise AssertionError("node exited %d\nstdout:\n%s\nstderr:\n%s" %
                             (proc.returncode, proc.stdout[-4000:], proc.stderr[-4000:]))
    idx = proc.stdout.find(_PROBE_END)
    if idx < 0:
        raise AssertionError("probe marker missing\nstdout:\n%s\nstderr:\n%s" %
                             (proc.stdout[-4000:], proc.stderr[-4000:]))
    out = json.loads(proc.stdout[idx + len(_PROBE_END):].strip().splitlines()[0])
    if "__err" in out:
        raise AssertionError("probe threw: " + out["__err"])
    return out


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class TestSharedPageCode(unittest.TestCase):
    """T8, T11, T18 and R5's popup half (plan step 3)."""

    @classmethod
    def setUpClass(cls):
        cls.web_dir = os.environ.get("BOB_RENDER_SMOKE_WEB_DIR") or page._WEB

    def _probe(self, body):
        return _run_probe(self.web_dir, body)

    def test_t8_script_renders_as_text_with_over_cap_notice(self):
        out = self._probe(r"""
ExplainCmd.target={ok:true,label:'claude haiku 5.5 - claude subscription',recipient:'Anthropic, with your Claude login',fp:'f1'};
var script='#!/bin/bash\n# comment <img src=x onerror=alert(1)>\necho `date` && ls';
var block=cmdBlockHtml(script);
out.blockHasImg=block.indexOf('<img')>=0;
out.blockHasHeading=/<h[1-6]/.test(block);
out.blockEscaped=block.indexOf('&lt;img src=x onerror=alert(1)&gt;')>=0;
out.blockKeepsBackticks=block.indexOf('echo `date` &amp;&amp; ls')>=0;
out.blockKeepsComment=block.indexOf('# comment')>=0;
out.blockHasPre=block.indexOf('<pre class="mdpre pcmd-pre">')>=0;
out.blockHasRaw=block.indexOf('data-raw=')>=0;
var d={id:'sid1',pending_commands:[{id:'toolu_1',cmd:'echo hi',len:80000,lines:3,desc:'',agent:'a1b2'}],pending_more:2};
var html=pendingCmdsHtml(d,true);
out.details=html.indexOf('<details class="pcmd" data-call="toolu_1" open>')>=0;
out.notice=html.indexOf('Showing the first 7 of 80,000 characters. Read the rest in the session\u2019s terminal before you approve.')>=0;
out.subagent=html.indexOf('in subagent: a1b2')>=0;
out.more=html.indexOf('2 more pending calls.')>=0;
""")
        self.assertFalse(out["blockHasImg"], "a script's <img> reached the page unescaped")
        self.assertFalse(out["blockHasHeading"], "a # comment line became a heading")
        self.assertTrue(out["blockEscaped"])
        self.assertTrue(out["blockKeepsBackticks"])
        self.assertTrue(out["blockKeepsComment"])
        self.assertTrue(out["blockHasPre"])
        self.assertTrue(out["blockHasRaw"])
        self.assertTrue(out["details"])
        self.assertTrue(out["notice"], "the over-cap notice did not show")
        self.assertTrue(out["subagent"])
        self.assertTrue(out["more"])

    def test_t11_keep_cmd_view_restores_scroll_and_open_state(self):
        out = self._probe(r"""
function el(id){ var pre={scrollTop:0,scrollLeft:0}; var e={open:true,pre:pre,_id:id,
  getAttribute:function(k){return k==='data-call'?this._id:null;},
  querySelector:function(sel){return sel==='.pcmd-pre'?this.pre:null;}}; return e; }
var a=el('x'); a.open=true; a.pre.scrollTop=120; a.pre.scrollLeft=7;
var b=el('y'); b.open=false; b.pre.scrollTop=3;
var list=[a,b];
var root={querySelectorAll:function(){return list;}};
var n=el('x'); n.open=false; n.pre.scrollTop=0; n.pre.scrollLeft=0;
var m=el('y'); m.open=true; m.pre.scrollTop=0;
var painted=0;
keepCmdView(root,function(){ painted++; list=[n,m]; });
out.painted=painted;
out.xOpen=n.open; out.xTop=n.pre.scrollTop; out.xLeft=n.pre.scrollLeft;
out.yOpen=m.open; out.yTop=m.pre.scrollTop;
""")
        self.assertEqual(out["painted"], 1)
        self.assertTrue(out["xOpen"], "an open block was closed after the repaint")
        self.assertEqual(out["xTop"], 120)
        self.assertEqual(out["xLeft"], 7)
        self.assertFalse(out["yOpen"], "a closed block was opened after the repaint")
        self.assertEqual(out["yTop"], 3)

    def test_t18_explain_row_states(self):
        out = self._probe(r"""
var calls=[];
fetch=function(url,opts){
  calls.push(url);
  if(url.indexOf('/api/session/explain/target')===0) return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve({ok:true,label:'claude haiku 5.5 - claude subscription',recipient:'Anthropic, with your Claude login',fp:'fp1'});}});
  return Promise.resolve({ok:true,status:202,json:function(){return Promise.resolve({state:'loading'});}});
};
var d={id:'sid1',pending_commands:[{id:'toolu_1',cmd:'rm -rf /',len:9,lines:1,desc:'',agent:''}]};
await explainTargetEnsure();
var idle=pendingCmdsHtml(d,true);
out.idleExplain=idle.indexOf('Explain with claude haiku 5.5 - claude subscription')>=0;
out.idleHint=idle.indexOf('Sends this script to Anthropic, with your Claude login.')>=0;
out.noNote=idle.indexOf('note:')<0;
explainStart('sid1','toolu_1');
var loading=pendingCmdsHtml(d,true);
out.loading=loading.indexOf('Asking claude haiku 5.5 - claude subscription\u2026')>=0;
ExplainCmd.state['toolu_1']={phase:'done',text:'<script>alert(1)</script>',model:'claude haiku 5.5'};
var done=pendingCmdsHtml(d,true);
out.doneLabel=done.indexOf('AI-generated by claude haiku 5.5. It can be wrong; read the script before you approve.')>=0;
out.doneEscaped=done.indexOf('&lt;script&gt;alert(1)&lt;/script&gt;')>=0;
out.doneRaw=done.indexOf('<script>alert(1)</script>')>=0;
ExplainCmd.state['toolu_1']={phase:'error',error:'No OpenRouter key saved.'};
var err=pendingCmdsHtml(d,true);
out.err=err.indexOf('No OpenRouter key saved.')>=0 && err.indexOf('Try again')>=0;
ExplainCmd.target={ok:false,label:'claude-mix',recipient:'',error:'The proxy is not running.'};
var bad=pendingCmdsHtml(d,true);
out.bad=bad.indexOf('disabled')>=0 && bad.indexOf('The proxy is not running.')>=0 && bad.indexOf('Choose the Explain model')>=0;
ExplainCmd.target=null; ExplainCmd.missing=true;
var miss=pendingCmdsHtml(d,true);
out.missing=miss.indexOf('not available in this build')>=0;
""")
        self.assertTrue(out["idleExplain"])
        self.assertTrue(out["idleHint"])
        self.assertTrue(out["noNote"], "an empty description still drew an Agent's note line")
        self.assertTrue(out["loading"])
        self.assertTrue(out["doneLabel"], "the AI-generated label did not name the answer's model")
        self.assertTrue(out["doneEscaped"], "a summary's <script> was not escaped")
        self.assertFalse(out["doneRaw"])
        self.assertTrue(out["err"])
        self.assertTrue(out["bad"], "ok:false did not show a disabled button, its error and Choose the Explain model")
        self.assertTrue(out["missing"])

    def test_f_opencall_renders_the_full_tool_input(self):
        out = self._probe(r"""
fetch=function(){ return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(
  {cmd:'',out:'10 matches',ok:true,tool:'Grep',done:true,cmd_len:0,out_len:10,
   input:{pattern:'<img src=x onerror=alert(1)>',path:'/tmp/x'}});}}); };
await openCall('c1',{sid:'s',route:null,cmd:'',title:'Grep'});
var b=document.getElementById('msgbody');
out.html=b.innerHTML; out.imgs=b.querySelectorAll('img').length; out.text=b.textContent;
out.heading=/<h[1-6]/.test(out.html);
out.copyRaw=out.html.indexOf('onclick="copyRaw(this)"')>=0;
out.raw=out.html.indexOf('data-raw=')>=0;
""")
        self.assertIn("Grep", out["html"], "the tool name is not shown")
        self.assertFalse(out["imgs"], "a tool input's <img> created a real element")
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", out["html"])
        self.assertIn("<img src=x onerror=alert(1)>", out["text"])
        self.assertFalse(out["heading"], "a tool input line became a heading")
        self.assertTrue(out["copyRaw"], "the input is not on the shared literal Copy path")
        self.assertTrue(out["raw"], "the input block carries no data-raw")
        self.assertIn("<pre class=\"mdpre pcmd-pre\">", out["html"])
        self.assertIn("10 matches", out["html"])

    def test_f_opencall_over_cap_notices_use_cmd_and_out_lengths(self):
        out = self._probe(r"""
fetch=function(){ return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(
  {cmd:'echo hi',out:'abc',ok:true,tool:'Bash',done:true,cmd_len:80000,out_len:250000,
   input:{command:'echo hi'}});}}); };
await openCall('c2',{sid:'s',route:null,cmd:'',title:'Command'});
var b=document.getElementById('msgbody');
out.html=b.innerHTML;
out.cmdNotice=out.html.indexOf('Showing the first 7 of 80,000 characters.')>=0;
out.outNotice=out.html.indexOf('Showing the first 3 of 250,000 characters.')>=0;
""")
        self.assertTrue(out["cmdNotice"], "the command's over-cap notice did not show")
        self.assertTrue(out["outNotice"], "the output's over-cap notice did not show")

    def test_f_opencall_without_input_is_todays_popup(self):
        out = self._probe(r"""
var replies=[{cmd:'ls -la',out:'total 0',ok:true},
             {cmd:'sleep 1',out:'',ok:true,done:false}];
fetch=function(){ var r=replies.shift();
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(r);}}); };
await openCall('c3',{sid:'s',route:null,cmd:'',title:'Command'});
var b=document.getElementById('msgbody');
out.html=b.innerHTML;
await openCall('c3',{sid:'s',route:null,cmd:'',title:'Command'});
out.pending=b.innerHTML;
""")
        self.assertIn("<div class=cmdcode>", out["html"])
        self.assertIn("ls -la", out["html"])
        self.assertIn("<pre class=cmdout>total 0</pre>", out["html"])
        self.assertNotIn("pcmd-cblock", out["html"], "an input block appeared with no input")
        self.assertNotIn("pcmd-cap", out["html"], "a cap notice appeared with no lengths")
        self.assertNotIn("data-raw", out["html"])
        self.assertIn("No output yet", out["pending"])
        self.assertNotIn("no output captured", out["pending"])

    def test_r5_popup_keeps_an_img_tag_as_text(self):
        out = self._probe(r"""
openText('Text','', 'look <img src=x onerror=alert(1)> here', {});
var b=document.getElementById('msgbody');
out.html=b.innerHTML;
out.imgs=b.querySelectorAll('img').length;
out.text=b.textContent;
""")
        self.assertNotIn("<img", out["html"])
        self.assertEqual(out["imgs"], 0, "the popup created a real <img> element")
        self.assertIn("look &lt;img", out["html"])
        self.assertIn("<img src=x onerror=alert(1)>", out["text"])


class TestClassicPendingRevealAndSearch(unittest.TestCase):
    """Step 9: T9/T9b (Classic), R8, and R9's Classic half, on the assembled page."""

    @classmethod
    def setUpClass(cls):
        cls.web_dir = os.environ.get("BOB_RENDER_SMOKE_WEB_DIR") or page._WEB
        cls.details = _fixture_details()

    def _probe(self, body):
        return _run_probe(self.web_dir, body, details=self.details)

    def test_t9_classic_shows_the_whole_pending_script(self):
        out = self._probe(r"""
var d=JSON.parse(JSON.stringify(__DETAILS__.claude));
cur=d.id; dSid=d.id; lastData=d;
var lines=[]; for(var i=1;i<=73;i++) lines.push('line '+i);
lines.push('echo LAST-LINE-9f');
var script=lines.join('\n');
d.decisions=[{id:'d1',kind:'permission',tool:'Bash',open:true,t:'2026-06-22T09:05:00Z',
  questions:[{q:'Allow **Bash**: echo LAST-LINE-9f',header:'',options:[]}],
  pending_commands:[{id:'toolu_1',cmd:script,len:script.length,lines:74,desc:'',agent:''}],pending_more:0}];
render(d);
var html=document.getElementById('dec').innerHTML;
out.last=html.indexOf('echo LAST-LINE-9f')>=0;
out.details=html.indexOf('class="pcmd"')>=0;
out.opened=html.indexOf('data-call="toolu_1" open')>=0;
out.label=html.indexOf('74-line script')>=0;
""")
        self.assertTrue(out["last"], "Classic lost the last line of the 74-line script")
        self.assertTrue(out["details"], "Classic has no pending-command block")
        self.assertTrue(out["opened"], "the decisions panel must show the script open")
        self.assertTrue(out["label"])

    def test_t9b_classic_remote_fence_is_literal_and_copyable(self):
        out = self._probe(r"""
var d=JSON.parse(JSON.stringify(__DETAILS__.claude));
cur=d.id; dSid=d.id; lastData=d;
var body=['#!/bin/bash','# comment line','echo one','echo two'].join('\r\n')+'\r\n';
var F='```';
var q='Allow **Bash**:\n'+F+'\n'+body+'\n'+F+'\nRun it in /tmp.';
d.decisions=[{kind:'permission',tool:'Bash',open:true,t:'2026-06-22T09:05:00Z',
  questions:[{q:q,header:'',options:[]}]}];
render(d);
var html=document.getElementById('dec').innerHTML;
// Parse the RENDERED markup with the real HTML parser: that is what proves the
// escaped data-raw round-trips, not a hand-rolled regex decoder.
var holder=document.createElement('div'); holder.innerHTML=html;
var rawEl=holder.querySelector('[data-raw]');
out.hasRaw=!!rawEl;
out.rawOk=!!rawEl && rawEl.getAttribute('data-raw')===body;
out.body=body;
out.headingFree=!/<h[1-6]/.test(html);
out.tail=html.indexOf('Run it in /tmp.')>=0;
out.copyWired=html.indexOf('onclick="copyRaw(this)"')>=0;
var copied=''; navigator.clipboard={writeText:function(t){copied=String(t);return Promise.resolve();}};
if(rawEl){ var copyBtn=rawEl.querySelector('button'); copyRaw(copyBtn); }
out.copied=copied;
// A permission question for another tool, and a mermaid fence, keep today's renderer.
d.decisions=[{kind:'permission',tool:'Edit',open:true,t:'2026-06-22T09:05:00Z',
  questions:[{q:'Allow **Edit**: x.py',header:'',options:[]}]}];
render(d);
out.otherTool=document.getElementById('dec').innerHTML.indexOf('data-raw')<0;
d.decisions=[{kind:'question',open:true,t:'2026-06-22T09:06:00Z',
  questions:[{q:'Pick one\n```mermaid\ngraph TD; A-->B\n```',header:'',options:[]}]}];
render(d);
var h2=document.getElementById('dec').innerHTML;
out.mermaid=h2.indexOf('data-raw')<0 && h2.indexOf('graph TD')>=0;
""")
        self.assertTrue(out["hasRaw"], "the remote script has no literal block")
        self.assertTrue(out["rawOk"], "data-raw does not decode to the script exactly (CR lost)")
        self.assertTrue(out["headingFree"], "a # comment line became a heading")
        self.assertTrue(out["tail"], "the description after the fence was dropped")
        self.assertTrue(out["copyWired"], "the block's Copy is not copyRaw")
        self.assertEqual(out["copied"], out["body"], "Copy did not hand over the exact script")
        self.assertTrue(out["otherTool"], "a non-Bash permission question changed")
        self.assertTrue(out["mermaid"], "a mermaid fence went through the script path")

    def test_r8_reveal_message_past_the_window(self):
        out = self._probe(r"""
var d=JSON.parse(JSON.stringify(__DETAILS__.claude));
cur=d.id; dSid=d.id; lastData=d;
function at(i){ return new Date(Date.UTC(2026,5,22,9,0,i)).toISOString(); }
var narr=[]; for(var i=0;i<45;i++) narr.push({t:at(i),text:'row '+i,id:'r'+i});
d.narrative=narr; d.narrative_total=narr.length;
d.requests=[{id:'p41',t:at(41),text:'request 41'}];
d.commands=[{id:'c1',cmd:'echo c1',ok:true,kind:'cmd',t:at(5)},
            {id:'c2',cmd:'echo c2',ok:true,kind:'cmd',t:at(6)}];
d.decisions=[{id:'dec1',kind:'question',open:false,answer:'ok',t:at(7),
  questions:[{q:'Which?',header:'',options:[]}]}];
render(d);
out.win0=_win.narr;
revealMessage({kind:'narration',key:'r40',t:''});
var n=document.getElementById('narr');
out.narrHit=n.children[40].classList.contains('reveal-hit');
out.narrScrolled=n.children[40]._scrolledIntoView===true;
out.win1=_win.narr;
revealMessage({kind:'prompt',key:'p41',t:''});
out.promptHit=document.getElementById('reqs').children[0].classList.contains('reveal-hit');
revealMessage({kind:'command',key:'c2',t:''});
out.cmdHit=document.getElementById('cmds').children[1].classList.contains('reveal-hit');
revealMessage({kind:'question',key:'dec1',t:''});
out.decHit=document.getElementById('dec').children[0].classList.contains('reveal-hit');
// No record id (a remote page): the closest message at or before its time.
d.narrative=[{t:at(3),text:'a',id:''},{t:at(2),text:'b',id:''},{t:at(1),text:'c',id:''}];
d.narrative_total=3; render(d);
revealMessage({kind:'narration',key:'',id:'',t:at(2)});
var rel=document.getElementById('narr').children;
out.byTimeIndex=-1;
for(var j=0;j<rel.length;j++){ if(rel[j].classList.contains('reveal-hit')){ out.byTimeIndex=j; break; } }
out.byTime=out.byTimeIndex>=0;
""")
        self.assertEqual(out["win0"], 30)
        self.assertTrue(out["narrHit"], "revealMessage did not reach the older narration row")
        self.assertTrue(out["narrScrolled"])
        self.assertGreater(out["win1"], 40, "the 30-row window was not raised")
        self.assertTrue(out["promptHit"], "a prompt record did not reveal")
        self.assertTrue(out["cmdHit"], "a command record did not reveal")
        self.assertTrue(out["decHit"], "a decision record did not reveal")
        self.assertTrue(out["byTime"], "a row with no record id was not found by time")
        self.assertEqual(out["byTimeIndex"], 1, "the closest message at or before its time")

    def test_r9_classic_popup_shows_the_answer_and_go_to_message(self):
        out = self._probe(r"""
// The smoke shim stubs timers; the widget debounces, so flush it on a microtask.
setTimeout=function(fn){ Promise.resolve().then(fn); return 0; };
clearTimeout=function(){};
var d=JSON.parse(JSON.stringify(__DETAILS__.claude));
cur=d.id; dSid=d.id; lastData=d;
function at(i){ return new Date(Date.UTC(2026,5,22,9,0,i)).toISOString(); }
var narr=[]; for(var i=0;i<45;i++) narr.push({t:at(i),text:'row '+i,id:'r'+i});
d.narrative=narr; d.narrative_total=narr.length; d.decisions=[];
render(d);
var hits=[
  {kind:'narration',key:'r41',t:at(41),text:'row 41',snippet:'row 41',marks:[]},
  {kind:'question',key:'q1',t:at(10),text:'Which?',snippet:'Which?',marks:[],
   decision:{open:false,answer:'Use Option B',questions:[{q:'Which?'}]}}
];
fetch=function(){return Promise.resolve({ok:true,status:200,json:function(){
  return Promise.resolve({q:'x',total:2,hits:hits});}});};
_detailSearchMount();
await SessionSearch.run('demo-claude','x');
SessionSearch.open(1);
out.answer=document.getElementById('msgbody').textContent.indexOf('Use Option B')>=0;
out.hasMsg=UI.nav.has('session:message');
SessionSearch.open(0);
out.gotoShown=document.getElementById('msggoto').style.display!=='none';
goToMessage();
out.revealed=document.getElementById('narr').children[41].classList.contains('reveal-hit');
""")
        self.assertTrue(out["answer"], "the decided question's answer is missing in the popup")
        self.assertTrue(out["hasMsg"], "app.js did not register the session:message target")
        self.assertTrue(out["gotoShown"], "Go to message is hidden with a handler behind it")
        self.assertTrue(out["revealed"], "Go to message did not reveal the row")

    def test_classic_and_control_room_share_the_widget_without_clobbering(self):
        out = self._probe(r"""
setTimeout=function(fn){ Promise.resolve().then(fn); return 0; };
clearTimeout=function(){};
var answer={q:'x',total:1,hits:[{kind:'narration',key:'k',t:'2026-06-22T09:00:01Z',
  text:'CLASSIC-HIT',snippet:'CLASSIC-HIT',marks:[]}]};
fetch=function(){return Promise.resolve({ok:true,status:200,json:function(){
  return Promise.resolve(answer);}});};
var d=JSON.parse(JSON.stringify(__DETAILS__.claude));
cur=d.id; dSid=d.id; lastData=d; render(d);
_detailSearchMount();
await SessionSearch.run(d.id,'alpha');
out.classicRows=document.getElementById('dresults').textContent.indexOf('CLASSIC-HIT')>=0;
// Leaving for Control Room gives the shared widget up.
out.released=_classicSearchRelease();
out.classicCleared=document.getElementById('dresults').textContent.indexOf('CLASSIC-HIT')<0;
// Control Room mounts its own host lazily and searches.
var crHost=document.createElement('div'); crHost.id='crhost'; document.body.appendChild(crHost);
answer={q:'x',total:1,hits:[{kind:'narration',key:'k',t:'2026-06-22T09:00:01Z',
  text:'CR-HIT',snippet:'CR-HIT',marks:[]}]};
SessionSearch.mount(crHost,{detail:function(){return {};}});
await SessionSearch.run(d.id,'beta');
out.crRows=crHost.textContent.indexOf('CR-HIT')>=0;
// A background Classic repaint (session reset) must not reset Control Room's search.
clearDetailSearch();
out.crKept=crHost.textContent.indexOf('CR-HIT')>=0;
// Back in Classic, its own search mounts its own host again.
answer={q:'x',total:1,hits:[{kind:'narration',key:'k',t:'2026-06-22T09:00:01Z',
  text:'CLASSIC-AGAIN',snippet:'CLASSIC-AGAIN',marks:[]}]};
_detailSearchMount();
await SessionSearch.run(d.id,'gamma');
out.classicAgain=document.getElementById('dresults').textContent.indexOf('CLASSIC-AGAIN')>=0;
out.crIntact=crHost.textContent.indexOf('CLASSIC-AGAIN')<0;
""")
        self.assertTrue(out["classicRows"], "Classic's search does not render in its own box")
        self.assertTrue(out["released"], "leaving Classic did not release the shared widget")
        self.assertTrue(out["classicCleared"], "Classic's rows were left behind on release")
        self.assertTrue(out["crRows"], "Control Room's own mount did not render")
        self.assertTrue(out["crKept"], "a background Classic repaint reset Control Room's search")
        self.assertTrue(out["classicAgain"], "Classic did not remount after returning")
        self.assertTrue(out["crIntact"], "Classic's run drew into Control Room's host")


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class TestModelsWrapperFixes(unittest.TestCase):
    """The resume confirmation (D11) and the 2027-01 visual-check fixes, in the assembled page."""

    @classmethod
    def setUpClass(cls):
        cls.web_dir = os.environ.get("BOB_RENDER_SMOKE_WEB_DIR") or page._WEB

    def _probe(self, body):
        return _run_probe(self.web_dir, body)

    _CONFIRM = r"""
var DATA={wrapper:{path:'/b/w1',name:'w1',kind:'mix',confidence:'exact',note:'',error:''},
  choices:[{path:'/b/w1',name:'w1',kind:'mix',label:'w1'}],models_kind:'mix',models_note:'',record:null,recreate:'',silent_gateway:false,
  default_blocked:{implementer:'server label'},default_fallbacks:{implementer:{from:'v/mid',to:'v/mid2',tier_unknown:false}}};
var MODELS={roles:[{id:'implementer',label:'Sonnet-tier',tier:'sonnet',hint:''}],tier_labels:{},labels:{},defaults:{roles:{}},openrouter:{},
  wrappers:[{path:'/b/w1',name:'w1',kind:'mix',pickable:['implementer'],servable_by_role:{implementer:['v/mid2']},roles:{}}]};
var posts=[];
fetch=function(u,o){ if(o&&o.method==='POST') posts.push(u);
  var b=u.indexOf('/api/session/wrapper')===0?DATA:u.indexOf('/api/models')===0?MODELS:{};
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(b);}}); };
async function tick(){ for(var i=0;i<20;i++) await null; }
async function ask(force){
  var s={v:'pending'};
  ExtModels.resumeChoice('sid1',!!force).then(function(v){ s.v=v; });
  await tick(); await tick();
  s.modal=document.querySelector('.ui-modal'); s.big=document.querySelector('.mixresume');
  s.text=s.modal?s.modal.textContent:'';
  s.labels=s.modal?s.modal.querySelectorAll('button').map(function(b){return b.textContent;}):[];
  s.press=async function(t){ s.modal.querySelectorAll('button').filter(function(b){return b.textContent===t;})[0].click(); await tick(); await tick(); };
  return s;
}
function pub(s){ return {v:s.v,modal:!!s.modal,big:!!s.big,text:s.text,labels:s.labels}; }
"""

    def test_resume_confirmation_just_resume(self):
        out = self._probe(self._CONFIRM + r"""
var s=await ask(); out.asked=pub(s); out.focus=document.activeElement.textContent;
out.kind=s.modal.querySelectorAll('button').filter(function(b){return b.textContent==='Just resume';})[0].getAttribute('data-kind');
await s.press('Just resume'); out.v=s.v; out.posts=posts.length; out.left=!!document.querySelector('.ui-modal');
DATA.default_blocked={}; DATA.default_fallbacks={}; out.direct=(await ask()).v;
""")
        self.assertEqual(out["asked"]["v"], "pending")
        self.assertTrue(out["asked"]["modal"])
        self.assertFalse(out["asked"]["big"], "the full resume dialog opened instead of the confirmation")
        self.assertIn("v/mid is not on your OpenRouter key. v/mid2 will be used for this run.", out["asked"]["text"])
        self.assertNotIn("tier is unknown", out["asked"]["text"])
        self.assertEqual(out["asked"]["labels"], ["Cancel", "Select models", "Just resume"])
        self.assertEqual((out["focus"], out["kind"]), ("Just resume", "solid"))
        self.assertEqual((out["v"], out["direct"]), ("/b/w1", "/b/w1"))       # the same value a direct resume returns
        self.assertEqual((out["posts"], out["left"]), (0, False))

    def test_resume_confirmation_select_models_opens_the_dialog_on_models(self):
        out = self._probe(self._CONFIRM + r"""
var s=await ask(); await s.press('Select models');
var big=document.querySelector('.mixresume'), sec=big&&big.querySelector('.mixresume-models');
out.v=s.v; out.big=!!big; out.open=!!(sec&&sec.open); out.selects=sec?sec.querySelectorAll('select').length:0;
out.small=!!document.querySelector('.ui-modal');
big.querySelectorAll('button').filter(function(b){return b.textContent==='Cancel';})[0].onclick(); await tick(); out.cancelled=s.v;
""")
        self.assertEqual((out["v"], out["big"], out["open"], out["small"]), ("pending", True, True, False))
        self.assertEqual(out["selects"], 1)
        self.assertIsNone(out["cancelled"])

    def test_resume_confirmation_escape_starts_nothing(self):
        out = self._probe(self._CONFIRM + r"""
var s=await ask();
document.dispatchEvent({type:'keydown',key:'Escape',preventDefault:function(){}}); await tick();
out.v=s.v; out.posts=posts.length; out.left=!!document.querySelector('.ui-modal')||!!document.querySelector('.mixresume');
s=await ask(); await s.press('Cancel'); out.cancel=s.v;
""")
        self.assertEqual(out, {"v": None, "posts": 0, "left": False, "cancel": None})

    def test_resume_confirmation_without_a_stand_in(self):
        out = self._probe(self._CONFIRM + r"""
DATA.default_fallbacks.implementer.to=null; var s=await ask(); out.one=pub(s);
await s.press('Cancel');
DATA.default_blocked.cheap='x'; DATA.default_fallbacks.cheap={from:'v/low',to:'v/low2',tier_unknown:false};
out.mixed=pub(await ask());
""")
        for key in ("one", "mixed"):
            self.assertIn("v/mid is not on your OpenRouter key, and Bob has no stand-in for it.", out[key]["text"])
            self.assertEqual(out[key]["labels"], ["Cancel", "Select models"])
        self.assertIn("v/low2 will be used", out["mixed"]["text"])

    def test_resume_confirmation_unknown_tier_and_missing_field(self):
        out = self._probe(self._CONFIRM + r"""
DATA.default_fallbacks.implementer.tier_unknown=true; var s=await ask(); out.unknown=pub(s); await s.press('Cancel');
delete DATA.default_fallbacks; s=await ask(); out.missing=pub(s); await s.press('Just resume'); out.v=s.v;
""")
        self.assertIn("v/mid2 will be used for this run (its tier is unknown).", out["unknown"]["text"])
        self.assertIn("is not on your OpenRouter key", out["missing"]["text"])
        self.assertNotIn("undefined", out["missing"]["text"])
        self.assertEqual(out["missing"]["labels"], ["Cancel", "Select models", "Just resume"])
        self.assertEqual(out["v"], "/b/w1")

    def test_forced_guessed_and_errored_resumes_still_open_the_full_dialog(self):
        out = self._probe(self._CONFIRM + r"""
async function big(force){ var s=await ask(force), r=[!!s.big,!!s.modal]; document.querySelector('.mixresume-backdrop').remove(); return r; }
out.forced=await big(true);
DATA.wrapper.confidence='guess'; out.guess=await big(false);
DATA.wrapper.confidence='exact'; DATA.wrapper.error='missing'; out.error=await big(false);
""")
        self.assertEqual(out, {"forced": [True, False], "guess": [True, False], "error": [True, False]})

    def test_escape_on_the_confirmation_leaves_the_terminal_overlay_open(self):
        out = self._probe(self._CONFIRM + r"""
CR.term.mount(document.body,{dialog:function(){},emit:function(){},on:function(){return function(){};}});
CR.term.open('sid1',{mode:'peek'});
function up(){ return document.querySelector('.cr-term-overlay').classList.contains('is-open'); }
var s=await ask(); out.before=up();
var ev={type:'keydown',key:'Escape',preventDefault:function(){this.defaultPrevented=true;}};
document.dispatchEvent(ev); await tick(); out.v=s.v; out.after=up();
document.dispatchEvent({type:'keydown',key:'Escape',preventDefault:function(){}}); out.second=up();
""")
        self.assertEqual(out, {"before": True, "v": None, "after": True, "second": False})

    def test_f1_a_refused_start_keeps_the_picker_open_with_the_reason(self):
        out = self._probe(r"""
async function tick(){ for(var i=0;i<20;i++) await null; }
var reply=[400,{error:'no healthy fallback for v/low'}], sent=[];
fetch=function(u,o){ if(u==='/api/term/pty'){ sent.push(JSON.parse(o.body).cwd); if(!reply) return Promise.reject(new Error('offline'));
    var r=reply; return Promise.resolve({ok:r[0]<400,status:r[0],json:function(){return Promise.resolve(r[1]);}}); }
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve({cwds:[]});}}); };
window.open=function(){ return {}; };
CR.dialogs.mount(document.body,{emit:function(){},on:function(){return function(){};}});
CR.term.mount(document.body,{dialog:function(n,p){CR.dialogs.open(n,p);},emit:function(){},on:function(){return function(){};}});
CR.term.openPicker('new'); await tick(); await tick();
function dlg(){ return document.querySelector('.cr-textfield-row'); }
async function start(){ var b=dlg().querySelector('button'); dlg().querySelector('input').value='/repo/x'; b.click(); await tick(); await tick(); await tick(); }
function see(){ var e=document.querySelectorAll('[role="alert"]').filter(function(n){return !n.hidden&&n.textContent;})[0];
  return {open:!!dlg(),err:e?e.textContent:'',inOverlay:!!(e&&e.closest('.cr-term-overlay')),path:dlg()?dlg().querySelector('input').value:'',
          off:dlg()?!!dlg().querySelector('button').disabled:null}; }
await start(); out.refused=see();
reply=null; await start(); out.offline=see();
reply=[200,{tty:'t1'}]; await start(); out.ok=see(); out.sent=sent;
out.toast=document.getElementById('toasts').textContent;
""")
        self.assertEqual(out["refused"], {"open": True, "err": "no healthy fallback for v/low", "inOverlay": False,
                                          "path": "/repo/x", "off": False})
        self.assertIn("Failed to reach the server", out["offline"]["err"])
        self.assertTrue(out["offline"]["open"])
        self.assertFalse(out["ok"]["open"], "a started session left the picker open")
        self.assertIn("Starting a new Claude session", out["toast"])            # visible with the terminal overlay closed

    def test_f5_dismiss_sits_in_its_own_banner(self):
        out = self._probe(r"""
function n(role){ return {wrapper:'/b/w',role:role,label:role,picked:'v/mid',used:'v/mid2',reason:'removed',saved_in:'bob'}; }
var box=ExtModels.fallbacks.show({tty:'t1',session:'s1',notices:[n('a'),n('b')]});
function ds(){ return box.querySelectorAll('button').filter(function(b){return b.textContent==='Dismiss';}); }
out.inside=ds().map(function(b){ return !!b.closest('.ui-banner'); });
out.cls=box.querySelectorAll('.ui-banner.mixnotice').length; out.ui=box.querySelectorAll('button').every(function(b){ return b.classList.contains('ui-btn'); });
ds()[0].click(); out.one=box.querySelectorAll('.ui-banner').length; out.still=!!box.parentNode;
ds()[0].click(); out.gone=!box.parentNode;
out.job=ExtModels.fallbacks.block([n('a')]).querySelectorAll('button').map(function(b){return b.textContent;});
""")
        self.assertEqual(out["inside"], [True, True])
        self.assertTrue(out["ui"])
        self.assertEqual(out["cls"], 2)                                         # the wrapping rules hang on this class
        self.assertEqual((out["one"], out["still"], out["gone"]), (1, True, True))
        self.assertEqual(out["job"], ["Use this from now on"])

    def test_f7_a_save_conflict_keeps_keyboard_focus_on_save(self):
        out = self._probe(r"""
async function tick(){ for(var i=0;i<20;i++) await null; }
var M={roles:[{id:'implementer',label:'Sonnet-tier',tier:'sonnet'}],tier_labels:{},labels:{},openrouter:{},litellm:{},catalog:[],
  defaults:{wrapper:'/b/w1',picker_wrapper:'',roles:{implementer:'v/a'},roles_raw:'implementer=v/a'},
  wrappers:[{path:'/b/w1',name:'w1',kind:'mix',pickable:['implementer'],servable:['v/a','v/b'],servable_by_role:{implementer:['v/a','v/b']}}]};
fetch=function(u,o){
  if(o&&o.method==='POST') return Promise.resolve({ok:false,status:409,json:function(){return Promise.resolve({error:'changed',current:'implementer=v/c'});}});
  var b=u.indexOf('/api/models')===0&&u.indexOf('openrouter')<0?JSON.parse(JSON.stringify(M)):u==='/api/config'?{OPENROUTER_ENABLED:true,MIX_ROLES:{value:'implementer=v/a'}}:{};
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(b);}}); };
CR.dialogs.mount(document.body,{emit:function(){},on:function(){return function(){};}});
CR.dialogs.open('config',{section:'Models'}); await tick(); await tick(); await tick();
function row(){ return document.querySelector('[data-help-anchor="cfg:MIX_ROLES"]'); }
var s=row().querySelector('select'); s.focus(); s.value='v/b'; s.dispatchEvent({type:'change'});
for(var i=0;i<6;i++) await tick();
var a=document.activeElement; out.text=a&&a.textContent; out.inAlert=!!(a&&a.closest('[role="alert"]')); out.live=!!(a&&row().contains(a));
""")
        self.assertEqual(out, {"text": "Save", "inAlert": True, "live": True})

    def test_resume_confirmation_names_a_failing_saved_pick_too(self):                      # screens 2, N6
        out = self._probe(self._CONFIRM + r"""
DATA.default_fallbacks.cheap={from:'v/low',to:'v/low2',tier_unknown:false,why:'removed from your OpenRouter key'};
var s=await ask(); out.two=pub(s); await s.press('Cancel');
DATA.default_fallbacks.cheap.to=null; out.none=pub(await ask());
""")
        self.assertIn("v/mid2 will be used for this run.", out["two"]["text"])
        self.assertIn("Your saved model v/low can't run now (removed from your OpenRouter key). v/low2 will be used for this run.",
                      out["two"]["text"])
        self.assertIn("Just resume", out["two"]["labels"])
        self.assertIn("v/low can't run now (removed from your OpenRouter key), and Bob has no stand-in for it.", out["none"]["text"])
        self.assertNotIn("Just resume", out["none"]["labels"])

    def test_full_resume_dialog_controls_are_themed_and_named(self):                        # screens 2, N1
        out = self._probe(self._CONFIRM + r"""
var s=await ask(); await s.press('Select models'); await tick();
var big=document.querySelector('.mixresume');
function name(n){ var l=n.closest('label'); return n.getAttribute('aria-label')||(l?l.textContent:'')||(n.tagName==='BUTTON'?n.textContent:''); }
out.controls=big.querySelectorAll('button').concat(big.querySelectorAll('select')).map(function(n){
  return [n.tagName,!!name(n).trim(),n.classList.contains(n.tagName==='SELECT'?'ui-input':'ui-btn')]; });
out.wrapper=big.querySelector('#mixresumewrap').getAttribute('aria-label');
var w=ExtModels.wrappers({wrappers:[],create_ready:true},function(){},function(){}), inp=w.querySelector('input');
out.create=[inp.getAttribute('aria-label'),inp.classList.contains('ui-input'),w.querySelectorAll('button').every(function(b){return b.classList.contains('ui-btn');})];
""")
        self.assertEqual(sorted(out["controls"]), [["BUTTON", True, True]] * 2 + [["SELECT", True, True]] * 2)
        self.assertEqual(out["wrapper"], "Wrapper")
        self.assertEqual(out["create"], ["New wrapper name", True, True])

    def test_start_on_an_empty_path_says_what_to_do(self):                                  # screens 2, N8
        out = self._probe(r"""
async function tick(){ for(var i=0;i<20;i++) await null; }
var posts=0;
fetch=function(u,o){ if(o&&o.method==='POST') posts++; return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve({cwds:[]});}}); };
CR.dialogs.mount(document.body,{emit:function(){},on:function(){return function(){};}});
CR.term.mount(document.body,{dialog:function(n,p){CR.dialogs.open(n,p);},emit:function(){},on:function(){return function(){};}});
CR.term.openPicker('new'); await tick(); await tick();
document.querySelector('.cr-textfield-row').querySelector('button').click(); await tick(); await tick();
var e=document.querySelectorAll('[role="alert"]').filter(function(n){return !n.hidden&&n.textContent;})[0];
out.err=e?e.textContent:''; out.open=!!document.querySelector('.cr-textfield-row'); out.posts=posts;
""")
        self.assertEqual(out, {"err": "Choose or type a directory first.", "open": True, "posts": 0})

    _CONFIG = r"""
async function tick(){ for(var i=0;i<60;i++) await null; }
function mix(n){ return {path:'/b/'+n,name:n,kind:'mix',pickable:[],servable:[],proxy:{running:false,live:[]}}; }
var M={roles:[{id:'implementer',label:'Sonnet-tier',tier:'sonnet'}],tier_labels:{},labels:{},openrouter:{},litellm:{installed:true},catalog:[],create_ready:true,
  defaults:{wrapper:'/b/w1',picker_wrapper:'',roles:{implementer:'v/a'},roles_raw:'implementer=v/a'},
  role_conflicts:{'/b/w1':[{role:'implementer',label:'Sonnet-tier',id:'v/a',reason:'gone',choices:['v/b']}]},
  wrappers:[mix('w1'),mix('w2')]}, posts=[];
fetch=function(u,o){ if(o&&o.method==='POST') posts.push(u);
  var b=u.indexOf('/api/models')===0&&u.indexOf('openrouter')<0&&u.indexOf('wrapper')<0?JSON.parse(JSON.stringify(M)):u==='/api/config'?{OPENROUTER_ENABLED:true}:{};
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(b);}}); };
CR.dialogs.mount(document.body,{emit:function(){},on:function(){return function(){};}});
CR.dialogs.open('config',{section:'Models'}); await tick(); await tick();
function cfg(){ return document.querySelector('.cr-dialog-config'); }
function hit(t,i){ return cfg().querySelectorAll('button').filter(function(b){return b.textContent===t;})[i||0]; }
"""

    def test_escape_in_the_fix_dialog_closes_only_it(self):                                 # screens 2, N3
        out = self._probe(self._CONFIG + r"""
function fix(){ return document.querySelectorAll('.ui-modal').filter(function(n){return n.textContent.indexOf('wrapper\'s own default')>=0;})[0]; }
hit('Fix').focus(); hit('Fix').click(); await tick();
out.open=!!fix(); out.role=fix()&&fix().getAttribute('role'); out.inside=!!(fix()&&fix().contains(document.activeElement));
document.dispatchEvent({type:'keydown',key:'Escape',preventDefault:function(){}}); await tick();
out.gone=!fix()&&!document.querySelector('.mixdlg'); out.config=!!cfg(); out.posts=posts.length; out.back=document.activeElement.textContent;
hit('Fix').click(); await tick(); fix().querySelectorAll('button').filter(function(b){return b.textContent==='Save';})[0].click(); await tick();
out.saved=posts.length;
""")
        self.assertEqual(out, {"open": True, "role": "dialog", "inside": True, "gone": True, "config": True, "posts": 0,
                               "back": "Fix", "saved": 1})

    def test_models_repaints_keep_keyboard_focus(self):                                     # screens 2, N5
        out = self._probe(self._CONFIG + r"""
function at(){ var a=document.activeElement, c=a&&a.closest&&a.closest('.mixwrapper');
  return [a&&a.textContent,c?c.querySelector('.mixpath').textContent:'',!!(a&&cfg().contains(a))]; }
async function push(){ document.dispatchEvent({type:'bob:models:changed'}); await tick(); await tick(); }
hit('Start proxy',1).focus(); await push(); out.push=at();
M.wrappers[1].proxy.restart={state:'restarting',start:true}; await push(); out.moving=at();
M.wrappers[1].proxy={running:true,live:[]}; hit('Rescan').focus(); await push(); out.rescan=at();
hit('Model catalog').focus(); var other=document.createElement('button'); document.body.appendChild(other);
document.dispatchEvent({type:'bob:models:changed'}); other.focus(); await tick(); await tick(); out.kept=document.activeElement===other;
""")
        self.assertEqual(out["push"], ["Start proxy", "/b/w2", True])
        self.assertEqual(out["moving"], ["Test", "/b/w2", True])               # its button is disabled: stay in the card
        self.assertEqual(out["rescan"][0], "Rescan")
        self.assertTrue(out["kept"], "a repaint took focus from where the user had moved")


@unittest.skipUnless(_HAS_NODE, "node not on PATH")
class TestReviewFixesW1(unittest.TestCase):
    """Reconciliation section C/B4 review fixes: C1, C2, B4, C4's shared.js part,
    C6 (T9b, above) and the two Go-to-message additions for W2."""

    @classmethod
    def setUpClass(cls):
        cls.web_dir = os.environ.get("BOB_RENDER_SMOKE_WEB_DIR") or page._WEB
        cls.details = _fixture_details()

    def _probe(self, body):
        return _run_probe(self.web_dir, body, details=self.details)

    def test_explain_target_settles_existing_cards_in_both_views(self):
        out = self._probe(r"""
var d=__DETAILS__.claude, root=document.createElement('div');
document.body.appendChild(root);
CR.detail.mount(root,{markdown:function(){return document.createElement('div');},emit:function(){},on:function(){return function(){};},dialog:function(){},go:function(){},toast:function(){}});
cur=dSid=d.id;
for(var outcome of ['success','failure']) {
  Object.assign(ExplainCmd,{target:null,missing:false,error:'',_target:null});
  var resolve, reject, hits=0;
  fetch=function(url){
    if(url!=='/api/session/explain/target') return new Promise(function(){});
    hits++;
    return new Promise(function(yes,no){resolve=yes;reject=no;});
  };
  var id='toolu_'+outcome;
  d=Object.assign({},d,{decisions:[{id:id,kind:'permission',tool:'Bash',open:true,
    questions:[{q:'Allow script?',options:[]}],pending_commands:[{id:id,cmd:'echo fixture',lines:1,desc:'Fixture note'}]}]});
  render(d);
  CR.detail.update({session:d,sid:d.id,now:d.now});
  var cards=[$('dec'),root.querySelector('.crd-panel[data-panel="decisions"]')];
  var details=cards.map(card=>card.querySelector('.pcmd'));
  details[0].open=false;
  details[1].open=true;
  var seen=out[outcome]={pending:cards.map(card=>card.textContent.includes('Reading the Explain model'))};
  var pending=ExplainCmd._target;
  if(outcome==='success') resolve({ok:true,status:200,json:function(){return Promise.resolve({ok:true,label:'fixture model',fp:'fp'});}});
  else reject(new Error('offline'));
  await pending;
  seen.text=cards.map(card=>card.textContent);
  seen.sameDetails=cards.every((card,i)=>card.querySelector('.pcmd')===details[i] && details[i].open===!!i);
  seen.fetches=hits;
}
""")
        for outcome, expected in [("success", "Explain with fixture model"),
                                  ("failure", "Couldn't reach Bob to read the Explain model.")]:
            with self.subTest(outcome=outcome):
                seen = out[outcome]
                self.assertEqual(seen["pending"], [True, True])
                self.assertEqual(seen["fetches"], 1)
                self.assertTrue(seen["sameDetails"])
                for text in seen["text"]:
                    self.assertIn(expected, text)
                    self.assertIn("Fixture note", text)
                    self.assertNotIn("Reading the Explain model", text)

    def test_c1_explain_click_posts_parent_session_not_tool_id(self):
        # A provider-shaped decision: its `id` IS the tool-call id (claude.py:4458),
        # so the two must reach the Explain POST as different values.
        out = self._probe(r"""
var d=JSON.parse(JSON.stringify(__DETAILS__.claude));
d.decisions=[{id:'toolu_9f',kind:'permission',tool:'Bash',open:true,t:'2026-06-22T09:05:00Z',
  questions:[{q:'Allow **Bash**: script',header:'Permission',options:[]}],
  pending_commands:[{id:'toolu_9f',cmd:'echo hi',len:7,lines:1,desc:'',agent:''}],pending_more:0}];
ExplainCmd.target={ok:true,label:'claude haiku',recipient:'Anthropic, with your Claude login',fp:'fp9'};
ExplainCmd.missing=false; ExplainCmd.error=''; ExplainCmd.state={};
var posted=[];
fetch=function(url,opts){
  posted.push({url:String(url),body:opts&&opts.body?String(opts.body):''});
  return Promise.resolve({ok:true,status:202,json:function(){return Promise.resolve({state:'loading'});}});
};
var root=document.createElement('div'); document.body.appendChild(root);
CR.detail.mount(root,{markdown:function(){return document.createElement('div');},emit:function(){},on:function(){return function(){};},dialog:function(){},go:function(){},toast:function(){}});
CR.detail.update({session:d,sid:d.id,now:d.now,refreshing:false});
var node=root._crDetail&&root._crDetail.node;
var btn=node?node.querySelector('.crd-panel[data-panel="decisions"] [data-explain]'):null;
out.btnFound=!!btn;
out.btnSid=btn?btn.getAttribute('data-sid'):'';
// Fire the page's one delegated click listener the way a browser does when the
// button is clicked (the shim's bubbling stops at document.body).
if(btn) document.dispatchEvent({type:'click',target:btn,preventDefault:function(){},stopPropagation:function(){}});
var post=null;
for(var i=0;i<posted.length;i++){ if(posted[i].url.indexOf('/api/session/explain')===0&&posted[i].body) post=posted[i]; }
out.session=''; out.call='';
out.posted=posted.length;
if(post){ try{ var b=JSON.parse(post.body); out.session=String(b.session||''); out.call=String(b.call||''); }catch(e){ out.parseErr=String(e); } }
// The Classic panel must carry the same parent sid (it falls back to `cur`).
ExplainCmd.state={};
cur=d.id; dSid=d.id; lastData=d; render(d);
var classicBtn=document.getElementById('dec').querySelector('[data-explain]');
out.classicSid=classicBtn?classicBtn.getAttribute('data-sid'):'';
""")
        self.assertTrue(out["btnFound"], "the Explain button did not render on the Control Room decision")
        self.assertGreater(out["posted"], 0, "clicking Explain made no POST")
        self.assertEqual(out["session"], "demo-claude", "Explain POSTed the wrong session id (btnSid=%r posted=%r)" % (out.get("btnSid"), out.get("posted")))
        self.assertEqual(out["call"], "toolu_9f", "Explain POSTed the wrong tool-call id")
        self.assertNotEqual(out["session"], out["call"],
                            "the tool-call id was used as the session id")
        self.assertEqual(out["classicSid"], "demo-claude",
                         "the Classic panel did not carry the parent session id")

    def test_c2_ask_modal_literal_crlf_script_copies_exactly(self):
        # 74 CRLF lines with tabs, backticks, # lines, a </script> and a long line:
        # the ask modal must use the literal builder (exact Copy, over-cap notice,
        # Explain row above the script), not a markdown fence.
        out = self._probe(r"""
var lines=[];
for(var i=1;i<=70;i++) lines.push('\tstep '+i+' `tick` #'+i);
lines.push('# a comment line');
lines.push('echo "<'+'/script>"');
lines.push('echo LAST-C2-'+new Array(41).join('9f'));
var body=lines.join('\r\n')+'\r\n';
var d={id:'toolu_c2',kind:'permission',tool:'Bash',open:true,t:'2026-06-22T09:05:00Z',
  questions:[{q:'Allow **Bash**: run it',header:'Permission',options:[]}],
  pending_commands:[{id:'toolu_c2',cmd:body,len:body.length+5000,lines:74,desc:'',agent:''}],pending_more:0};
ExplainCmd.target={ok:true,label:'claude haiku',recipient:'Anthropic, with your Claude login',fp:'fp'};
ExplainCmd.missing=false; ExplainCmd.error=''; ExplainCmd.state={};
var ui={sid:'demo-claude',timelineEntries:[{kind:'ask',key:'k0',t:'2026-06-22T09:05:00Z',id:'dec1',decision:d}]};
CR.detail._internal.openTimelineEntry(ui,0);
var mb=document.getElementById('msgbody');
var rawEl=mb.querySelector('.pcmd-cblock');
out.hasBlock=!!rawEl;
out.rawOk=!!rawEl && rawEl.getAttribute('data-raw')===body;
out.hasCap=mb.innerHTML.indexOf('Showing the first')>=0 && mb.innerHTML.indexOf('characters')>=0;
out.hasExplain=!!mb.querySelector('[data-explain]');
var html=mb.innerHTML;
out.summaryAbove=html.indexOf('data-explain')>=0 && html.indexOf('data-raw')>=0 && html.indexOf('data-explain')<html.indexOf('data-raw');
out.copyInToolbar=!!mb.querySelector('.pcmd-toolbar button');
var copied=''; navigator.clipboard={writeText:function(t){copied+=String(t);return Promise.resolve();}};
if(rawEl){ copyRaw(rawEl.querySelector('button')); }
out.copied=copied; out.body=body;
// With no exact clipboard the fallback must SAY it cannot, never hand over an
// LF-normalised script silently.
var toasted=''; UI.toast=function(m){toasted=String(m);};
navigator.clipboard={writeText:function(){return Promise.reject(new Error('denied'));}};
var fbBtn=rawEl.querySelector('button');
copyRaw(fbBtn);
await Promise.resolve(); await Promise.resolve();
out.fallbackSays=toasted.indexOf('line endings')>=0 || fbBtn.innerHTML.indexOf('Copy failed')>=0;
""")
        self.assertTrue(out["hasBlock"], "the ask modal did not use the literal script block")
        self.assertTrue(out["rawOk"], "the script did not round-trip exactly (CR lost)")
        self.assertTrue(out["hasCap"], "the ask modal omitted the over-cap notice")
        self.assertTrue(out["hasExplain"], "the ask modal omitted the Explain row")
        self.assertTrue(out["summaryAbove"], "the summary/Explain row is not above the script")
        self.assertTrue(out["copyInToolbar"], "Copy is not in the in-flow toolbar")
        self.assertEqual(out["copied"], out["body"], "Copy did not hand over the exact 74-line script")
        self.assertTrue(out["fallbackSays"], "the CR fallback copied silently or gave no notice")

    def test_c2_copy_focus_survives_a_poll_repaint(self):
        out = self._probe(r"""
ExplainCmd.target={ok:true,label:'m',recipient:'r',fp:'f'};
ExplainCmd.missing=false; ExplainCmd.error=''; ExplainCmd.state={};
var d={id:'toolu_1',pending_commands:[{id:'toolu_1',cmd:'echo hi',len:7,lines:1}]};
var root=document.createElement('div'); document.body.appendChild(root);
root.innerHTML=pendingCmdsHtml(d,true,'s');
var btn=root.querySelector('.pcmd-copy');
btn.focus();
out.before=document.activeElement===btn;
keepCmdView(root,function(){ root.innerHTML=pendingCmdsHtml(d,true,'s'); });
out.afterCopy=document.activeElement===root.querySelector('.pcmd-copy');
var ex=root.querySelector('[data-explain]');
if(ex){ ex.focus(); keepCmdView(root,function(){ root.innerHTML=pendingCmdsHtml(d,true,'s'); }); }
out.afterExplain=!!ex && document.activeElement===root.querySelector('[data-explain]');
""")
        self.assertTrue(out["before"], "the Copy button could not be focused")
        self.assertTrue(out["afterCopy"], "a poll repaint dropped Copy's focus")
        self.assertTrue(out["afterExplain"], "a poll repaint dropped the Explain button's focus")

    def test_b4_late_popup_response_is_dropped(self):
        out = self._probe(r"""
cur='s1';
var resolvers=[];
fetch=function(url){
  if(String(url).indexOf('/api/output')===0){
    return new Promise(function(r){ resolvers.push(function(){ r({ok:true,status:200,json:function(){return Promise.resolve({cmd:'OLD',out:'OLD-OUT',ok:true});}}); }); });
  }
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve({});}});
};
// replaced: a newer popup opens before the first answer lands
var p1=openCall('c1',{sid:'s1',route:null,cmd:'OLD',title:'Command'});
openText('Newer','','NEWER-BODY',{});
resolvers.shift()();
await p1;
var mb=document.getElementById('msgbody');
out.newerKept=mb.innerHTML.indexOf('NEWER-BODY')>=0;
out.oldGone=mb.innerHTML.indexOf('OLD-OUT')<0;
// closed: the popup closes before the answer lands
var p2=openCall('c2',{sid:'s1',route:null,cmd:'OLD',title:'Command'});
mb.innerHTML='SENTINEL-CLOSED';
closeMsg();
resolvers.shift()();
await p2;
out.closedKept=mb.innerHTML.indexOf('SENTINEL-CLOSED')>=0;
""")
        self.assertTrue(out["newerKept"], "a late answer overwrote a newer popup")
        self.assertTrue(out["oldGone"], "the new popup shows the older call's output")
        self.assertTrue(out["closedKept"], "a late answer wrote into a closed popup")

    def test_c4_stale_explain_target_is_not_refetched_on_repaint(self):
        out = self._probe(r"""
var hits=0;
fetch=function(url){
  if(String(url).indexOf('/api/session/explain/target')===0) hits++;
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve({ok:true,label:'m',recipient:'r',fp:'f'});}});
};
ExplainCmd.target={ok:true,label:'m',recipient:'r',fp:'f'};
ExplainCmd.at=Date.now()-61000; ExplainCmd.missing=false; ExplainCmd.error='';
var d={id:'toolu_1',pending_commands:[{id:'toolu_1',cmd:'echo hi',len:7,lines:1}]};
pendingCmdsHtml(d,true,'s');
pendingCmdsHtml(d,true,'s');
out.repaintHits=hits;
// A real config change (at=0 + refresh) still fetches once.
var before=hits; ExplainCmd.at=0; await explainTargetRefresh();
out.refreshHits=hits-before;
""")
        self.assertEqual(out["repaintHits"], 0, "a repaint refetched a stale Explain target")
        self.assertEqual(out["refreshHits"], 1, "a config change did not refresh the Explain target")

    def test_openmsg_offers_go_to_message_and_fallback_notice(self):
        out = self._probe(r"""
cur='demo-claude';
curNarr=[{id:'r41',t:'2026-06-22T09:00:01Z',text:'hello'}];
var opened=null, toasts=[];
var realOpen=UI.nav.open, realToast=UI.toast;
UI.nav.open=function(t,a){ opened={t:t,a:a}; return true; };
UI.toast=function(m){ toasts.push(String(m)); };
openMsg(0);
out.gotoKind=POPUP_GOTO&&POPUP_GOTO.kind;
out.gotoKey=POPUP_GOTO&&POPUP_GOTO.key;
out.gotoSid=POPUP_GOTO&&POPUP_GOTO.sid;
goToMessage();
out.target=opened&&opened.t;
out.gotoArg=opened&&opened.a&&opened.a.goto&&opened.a.goto.kind;
// A thinking jump that fell back to its turn's prompt says so.
toasts.length=0;
POPUP_GOTO={kind:'narration',key:'x',t:'2026-06-22T09:00:01Z',sid:'demo-claude',fallback:true};
goToMessage();
out.toastFallback=toasts.length?toasts[toasts.length-1]:'';
// No fallback: no notice.
toasts.length=0;
POPUP_GOTO={kind:'narration',key:'x',t:'2026-06-22T09:00:01Z',sid:'demo-claude'};
goToMessage();
out.toastPlain=toasts.length;
UI.nav.open=realOpen; UI.toast=realToast;
""")
        self.assertEqual(out["gotoKind"], "narration", "openMsg did not carry a Go-to-message target")
        self.assertEqual(out["gotoKey"], "r41")
        self.assertEqual(out["gotoSid"], "demo-claude")
        self.assertEqual(out["target"], "session:message", "Go to message used the wrong nav target")
        self.assertEqual(out["gotoArg"], "narration")
        self.assertEqual(out["toastFallback"],
                         "No reply followed this thinking. Showing the prompt from that turn.")
        self.assertEqual(out["toastPlain"], 0, "the fallback notice showed without a fallback")


if __name__ == "__main__":
    unittest.main()