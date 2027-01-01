"""Leg 2 of the real-path deep-link plan: the client router.

Runs the real assembled bundle under Node with a location/history shim and
checks parse/format round-trips for every view route (including an ``auggie:``
session id), the one-boot replaceState, hash migration for #help/#config, the
popstate re-render, and the XSS/traversal segments staying one opaque id.

Python-side source assertions pin the router surface and the security
requirement that no web file builds a /api/file or /api/diff URL carrying a
raw ``path=``/``file=`` parameter.
"""
import json
import os
import re
import unittest
from pathlib import Path

from tests import _websrc
from tests.test_cr_rail_cap_and_selection import (
    _DOM_MID,
    _HAS_NODE,
    _dom_preamble,
    _extract_marker_json,
    _run_node,
)


def _bundle_js():
    from bob import page
    html = page.build_page()
    matches = list(re.finditer(r"<script[^>]*>(.*?)</script>", html, re.DOTALL))
    if not matches:
        raise AssertionError("No <script> tag found in assembled page")
    return matches[-1].group(1)


# The shared fake DOM has no history and a read-only location stub. Install a
# real-enough one before the bundle loads: pushState/replaceState update
# pathname/search/hash, and addEventListener records the router's popstate.
_PRE = r"""
window.location = {
  href: "http://localhost/", search: "", pathname: "/", hash: "",
  host: "localhost", hostname: "localhost", origin: "http://localhost"
};
window.history = (function () {
  function set(url) {
    var m = /^([^?#]*)(\?[^#]*)?(#.*)?$/.exec(String(url || "/"));
    window.location.pathname = m[1] || "/";
    window.location.search = m[2] || "";
    window.location.hash = m[3] || "";
    window.location.href = "http://localhost" + window.location.pathname +
      window.location.search + window.location.hash;
  }
  return {
    state: null,
    pushState: function (s, t, u) { this.state = s; set(u); },
    replaceState: function (s, t, u) { this.state = s; set(u); }
  };
})();
window.__listeners = {};
window.addEventListener = function (type, fn) {
  (window.__listeners[type] = window.__listeners[type] || []).push(fn);
};
window.removeEventListener = function () {};
"""

_TAIL = r"""
function countTag(node, tag) {
  return (node.tagName === tag ? 1 : 0) +
    (node._children || []).reduce(function (n, c) { return n + countTag(c, tag); }, 0);
}
function allTextIn(node) {
  var out = [];
  (function walk(n) {
    if (n.tagName === '#TEXT') { out.push(n.textContent || ''); return; }
    (n._children || []).forEach(walk);
  })(node);
  return out.join('');
}
var out = {};
var cases = [
  "/", "/board", "/sessions", "/sessions?q=a%20b",
  "/session/auggie%3As1", "/session/auggie%3As1/panel/files",
  "/session/abc/diff/0123456789abcdef", "/session/abc/cmd/c1",
  "/session/abc/plan/0123456789abcdef?rev=2",
  "/insights", "/plans", "/plans/artifacts",
  "/config/Models", "/config/Models?show=cfg%3ANOTIFY_CMD",
  "/config/Models/catalog", "/help", "/help/topic/ref%3Akeyboard",
  "/help/guide/launch/login", "/help/search?q=live%20window",
  "/flags", "/terminals", "/term/ttys000", "/new", "/new/folder",
  "/pending", "/pending/p1",
  "/search", "/search?q=a%20b", "/search?q=a%20b&type=session"
];
out.searchRoute = UI.route.parse("/search", "?q=a%20b&type=session");
out.roundTrip = cases.map(function (url) {
  var qi = url.indexOf('?');
  var path = qi < 0 ? url : url.slice(0, qi);
  var search = qi < 0 ? '' : url.slice(qi);
  var route = UI.route.parse(path, search);
  var formatted = UI.route.format(route);
  var again = UI.route.parse(formatted.split('?')[0], formatted.indexOf('?') < 0 ? '' : formatted.slice(formatted.indexOf('?')));
  return { url: url, name: route.name, formatted: formatted, same: UI.route.same(route, again) };
});

// Hash migration: legacy #help/#config become real paths with replaceState.
window.location.pathname = "/"; window.location.search = ""; window.location.hash = "#help/topic/ref:keyboard";
var mh = UI.route.migrateHash();
out.migrateHelp = { name: mh && mh.name, path: window.location.pathname, search: window.location.search, hash: window.location.hash };
window.location.hash = "#config/Server?show=cfg:NOTIFY_CMD";
var mc = UI.route.migrateHash();
out.migrateConfig = { name: mc && mc.name, section: mc && mc.section, show: mc && mc.show,
  path: window.location.pathname, search: window.location.search, hash: window.location.hash };

// Boot: one replaceState, then push (go) and replace (sync) semantics.
window.location.pathname = "/"; window.location.search = ""; window.location.hash = "";
UI.route.on(function (r) { out.lastRoute = r && r.name; });
UI.route.start();
out.bootPath = window.location.pathname;
UI.route.go({ name: "session", sid: "auggie:s1" });
out.goPath = window.location.pathname;
UI.route.sync({ name: "sessions", q: "x" });
out.syncUrl = window.location.pathname + window.location.search;

// popstate re-renders from the URL.
window.location.pathname = "/board"; window.location.search = "";
(window.__listeners.popstate || []).forEach(function (fn) { fn({}); });
out.popName = UI.route.current() && UI.route.current().name;

// The hashchange fallback must not let the legacy handler overwrite the
// migrated path (showView('help') used to push /help over a topic link).
window.location.pathname = "/"; window.location.search = "";
window.location.hash = "#help/topic/ref:keyboard";
window.CR.boot.routeFromHash();
out.hashFallback = {
  path: window.location.pathname,
  name: UI.route.current() && UI.route.current().name
};

// XSS and encoded-separator segments are text/one id, never markup.
var x = UI.route.parse("/session/<img onerror>");
out.xss = { sid: x.sid, url: UI.route.format(x), again: UI.route.parse(UI.route.format(x)).sid };
var t = UI.route.parse("/session/..%2f..%2fetc");
out.traversal = {
  sid: t.sid, url: UI.route.format(t),
  segments: UI.route.format(t).split("/").length,
  again: UI.route.parse(UI.route.format(t)).sid
};
var host = makeReal("div");
host.appendChild(UI.route.errorState("DL-SESSION", { label: "sessions", route: { name: "sessions" } }));
out.errorState = {
  text: allTextIn(host),
  imgs: countTag(host, "img"),
  svgs: countTag(host, "svg"),
  code: host._children[0] && host._children[0].getAttribute("data-code")
};

// Prototype-chain segments are not route names.
out.proto = ["constructor", "toString", "hasOwnProperty", "__proto__"].map(function (seg) {
  return UI.route.parse("/session/abc/" + seg).name;
});
// Panel validity comes from the detail view's exported keys.
out.panelNames = UI.route.panels;

// The report gate is the server's: a loopback alias must still reach the API.
window.__reportPosts = 0;
window.fetch = function () {
  window.__reportPosts++;
  return Promise.resolve({ status: 200 });
};
window.location.hostname = "[::1]";
UI.route.report("DL-ROUTE", "route", { view: "probe", resolver: "probe" });
out.remoteReport = window.__reportPosts;
console.log("===UI_ROUTES===" + JSON.stringify(out));
"""


def _run_routes():
    script = "\n".join([_dom_preamble(), _PRE, _bundle_js(), _DOM_MID, _TAIL])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("ui-routes harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===UI_ROUTES===")


_STANDALONE_TAIL = r"""
var calls = 0;
UI.route.on(function () { calls++; });
var started = UI.route.start();
(window.__listeners.popstate || []).forEach(function (fn) { fn({}); });
console.log("===STANDALONE===" + JSON.stringify({
  calls: calls, started: started, current: UI.route.current()
}));
"""


def _run_standalone_terminal():
    pre = _PRE.replace('search: "", pathname: "/"', 'search: "?tty=t1", pathname: "/"')
    script = "\n".join([_dom_preamble(), pre, _bundle_js(), _DOM_MID, _STANDALONE_TAIL])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("standalone harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===STANDALONE===")


@unittest.skipUnless(_HAS_NODE, "node not installed")
class UiRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_routes()

    def test_every_view_route_round_trips(self):
        for row in self.out["roundTrip"]:
            with self.subTest(url=row["url"]):
                self.assertTrue(row["same"], row)
                self.assertTrue(row["formatted"].startswith("/"), row)
                self.assertNotIn("<", row["formatted"])

    def test_auggie_id_is_one_encoded_segment(self):
        row = [r for r in self.out["roundTrip"] if r["url"] == "/session/auggie%3As1"][0]
        self.assertEqual(row["name"], "session")
        self.assertEqual(row["formatted"], "/session/auggie%3As1")

    def test_search_route_round_trips_query_and_type(self):
        self.assertEqual(self.out["searchRoute"]["name"], "search")
        self.assertEqual(self.out["searchRoute"]["q"], "a b")
        self.assertEqual(self.out["searchRoute"]["type"], "session")
        row = [r for r in self.out["roundTrip"]
               if r["url"] == "/search?q=a%20b&type=session"][0]
        self.assertEqual(row["name"], "search")
        self.assertEqual(row["formatted"], "/search?q=a%20b&type=session")

    def test_hash_migration_to_real_paths(self):
        self.assertEqual(self.out["migrateHelp"], {
            "name": "help.topic", "path": "/help/topic/ref%3Akeyboard",
            "search": "", "hash": ""
        })
        self.assertEqual(self.out["migrateConfig"], {
            "name": "config", "section": "Server", "show": "cfg:NOTIFY_CMD",
            "path": "/config/Server", "search": "?show=cfg%3ANOTIFY_CMD", "hash": ""
        })

    def test_boot_replaces_then_go_pushes_and_sync_replaces(self):
        self.assertEqual(self.out["bootPath"], "/")
        self.assertEqual(self.out["goPath"], "/session/auggie%3As1")
        self.assertEqual(self.out["syncUrl"], "/sessions?q=x")
        self.assertEqual(self.out["popName"], "board")

    def test_hash_fallback_does_not_overwrite_the_migrated_path(self):
        self.assertEqual(self.out["hashFallback"], {
            "path": "/help/topic/ref%3Akeyboard", "name": "help.topic"
        })

    def test_xss_and_encoded_slash_stay_one_id(self):
        self.assertEqual(self.out["xss"]["sid"], "<img onerror>")
        self.assertEqual(self.out["xss"]["again"], "<img onerror>")
        self.assertNotIn("<", self.out["xss"]["url"])
        self.assertEqual(self.out["traversal"]["sid"], "../../etc")
        self.assertEqual(self.out["traversal"]["again"], "../../etc")
        self.assertEqual(self.out["traversal"]["segments"], 3)
        self.assertIn("..%2F..%2Fetc", self.out["traversal"]["url"])

    def test_error_state_is_text_only(self):
        self.assertEqual(self.out["errorState"]["imgs"], 0)
        self.assertEqual(self.out["errorState"]["svgs"], 0)
        self.assertEqual(self.out["errorState"]["code"], "DL-SESSION")
        self.assertIn("DL-SESSION", self.out["errorState"]["text"])

    def test_prototype_segments_are_not_route_names(self):
        self.assertEqual(self.out["proto"], ["error", "error", "error", "error"])

    def test_panel_names_come_from_the_detail_view(self):
        self.assertEqual(self.out["panelNames"], [
            "decisions", "agentplan", "prs", "links", "summary", "plan",
            "files", "commands", "agents", "run", "terminal",
            "images", "timeline", "heartbeat", "spine",
        ])

    def test_report_gate_is_server_owned(self):
        self.assertEqual(self.out["remoteReport"], 1)

    def test_standalone_terminal_tab_has_no_router_listener(self):
        out = _run_standalone_terminal()
        self.assertEqual(out["calls"], 0)
        self.assertIsNone(out["started"])
        self.assertIsNone(out["current"])


class UiRouteSourceTests(unittest.TestCase):
    """The repo's source-scan style (test_ui_modules / test_cr_*): the router
    surface exists, and no web file builds a raw-path API URL."""

    def test_router_surface(self):
        src = _websrc.read("ui.js")
        for needle in ("parse: parse", "format: format", "go: go", "sync: sync",
                       "start: start", "migrateHash: migrateHash",
                       "errorState: errorState", "mountError: mountError"):
            self.assertIn(needle, src)

    def test_no_raw_path_api_url_in_web_sources(self):
        pattern = re.compile(r"/api/(?:file|diff)\?[^\s\"'`]*[?&](?:path|file)=")
        offenders = []
        for name in sorted(os.listdir(_websrc.WEB)):
            if not name.endswith(".js"):
                continue
            if pattern.search(_websrc.read(name)):
                offenders.append(name)
        self.assertEqual(offenders, [])

    def test_server_no_longer_reads_raw_path_params(self):
        src = _websrc.read("../server.py")
        self.assertNotIn('qs.get("file", [""])[0]', src)
        self.assertNotIn('qs.get("path", [""])[0]', src)

    def test_config_sections_match_the_dialog_literal(self):
        src = _websrc.read("ext_cr_dialogs.js")
        lists = re.findall(r"var (?:CONFIG_SECTIONS|sections)\s*=\s*\[([^\]]*)\]", src)
        self.assertEqual(len(lists), 2)
        values = [re.findall(r"'([^']+)'", body) for body in lists]
        self.assertEqual(values[0], values[1])

    def test_search_is_a_shell_root_but_api_routes_are_not(self):
        # server.py serves the SPA only when is_shell_path() is true; /api/*
        # must stay on the API side of that split (it is checked first).
        from bob import deeplink
        self.assertIn("search", deeplink.SHELL_ROOTS)
        self.assertTrue(deeplink.is_shell_path("/search?q=a&type=session"))
        self.assertFalse(deeplink.is_shell_path("/api/list/page"))
        self.assertFalse(deeplink.is_shell_path("/api/search/all"))


if __name__ == "__main__":
    unittest.main()

@unittest.skipUnless(_HAS_NODE, "node not installed")
class ControlRoomSearchRoutes(unittest.TestCase):
    def probe(self, tail, register=False):
        from tests import _remote_fixture as fixture
        js = _bundle_js()
        if register:
            # The shell bootstrap needs layout; isolate its parent-view mount.
            # Keep the actual navigation handlers and drill dispatch intact.
            start = js.index("  function openSessionDialog(route")
            end = js.index("  function openBoardForGlobal()", start)
            router = js[start:end].replace("if (crOnly[route.name]) setView('cr');", "")
            router = router.replace("    openSessionParent(sid);", "")
            router = router.replace("      var mode = getUiMode();", "      var mode = 'next';")
            router = router.replace("          setView('cr');\n          ensureMounted();", "")
            js = js[:start] + router + js[end:]
            boot = js.index("  function init() {\n    buildRoots();")
            at = js.index("  setTimeout(init, 0);", boot)
            js = js[:at] + js[at:].replace("  setTimeout(init, 0);",
                "  registerNav(); window.__crRouteBus = {emit:emit,on:on};", 1)
        suffix = [tail, _DOM_MID] if register else [_DOM_MID, tail]
        return fixture._run_node_harness("\n".join([_dom_preamble(), fixture._PRE, js, *suffix]))

    def test_back_looks_through_route_less_popup_only_for_agent_map(self):
        from tests import _remote_fixture as fixture
        result = self.probe(fixture._SNAP_JS + r"""
var out = {};
UI.route.on(CR.boot.renderRoute);
UI.route.start();
CR.dialogs.open('agent-map', {sessionId:'s',session:{meta:{title:'T'},
    agents_bg:[{aid:'a1',state:'running'}]},focus:'a1',route:{name:'session.agents',sid:'s'}});
openText('Call','', 'A tool call', null);
out.frontRoute = UI.modals.front().route || null;
out.mapRoute = UI.modals.topRouted().route.name;
out.before = snap('before-back');
history.back();
out.after = snap('after-back');
out.popupHidden = document.getElementById('msgmodal').style.display === 'none';
console.log('===ROUTE_TEARDOWN===' + JSON.stringify(out));
""")
        self.assertIsNone(result["frontRoute"])
        self.assertEqual(result["mapRoute"], "session.agents")
        self.assertEqual(result["before"]["url"], "/session/s/agents")
        self.assertEqual(result["after"]["url"], "/")
        self.assertEqual(result["after"]["wraps"], 0)
        self.assertFalse(result["after"]["front"])
        self.assertTrue(result["popupHidden"])

    def test_back_under_config_popup_still_matches_base(self):
        from tests import _remote_fixture as fixture
        path = Path(__file__).with_name("fixtures") / "route_teardown_956453c.json"
        expected = json.loads(path.read_text())["sequences"]["M3d"]
        self.assertEqual(self.probe(fixture._M3D_TAIL), expected)

    def test_agent_nav_forwards_focus_step_key_and_paging(self):
        result = self.probe(r"""
(async function () {
  const out = {urls:[]};
  cur = 's'; lastData = {id:'s', agents_bg:[{aid:'a1'}]};
  pick = poll = loadSide = function () {};
  CR.dialogs.open = function (name, args) { out.dialog = [name,args.focus,args.at,args.key,args.routePush]; };
  CR.dialogs.update = function (args) { out.update = [args.kind,args.aid,args.seq]; };
  sessJSON = async function (url) { out.urls.push(url); return {steps:[]}; };
  out.handled = UI.nav.open('session:item', {route:{name:'session.agents',sid:'s'},
    focus:'a1',at:{step:'call:/x'},key:'abc'});
  __crRouteBus.emit('cr:drill-request', {kind:'agent',sessionId:'s',arg:'a1',reply:'agent-map',
    full:true,at:'call:/x',from:0,seq:4});
  await Promise.resolve();
  console.log('===ROUTE_TEARDOWN===' + JSON.stringify(out));
})().catch(e => { console.error(e); process.exitCode=1; });
""", register=True)
        self.assertTrue(result["handled"])
        self.assertEqual(result["dialog"], ["agent-map", "a1", {"step":"call:/x"}, "abc", True])
        self.assertEqual(result["urls"], ["/api/agent?id=s&agent=a1&full=1&from=0&at=call%3A%2Fx"])
        self.assertEqual(result["update"], ["agent-detail", "a1", 4])

    def test_route_opens_the_matched_edit_not_the_last_edit(self):
        result = self.probe(r"""
(async function () {
  const out = {urls:[]}, ref = 'abcdef0123456789', path = '/file';
  cur = 's'; lastData = {id:'s',files:[{path,ref}]};
  pick = poll = loadSide = function () {};
  __crRouteBus.on('dialog:open', function (x) { out.dialog = [x.name,x.data.diff,x.data.routePush]; });
  sessJSON = async function (url) {
    out.urls.push(url);
    return url.startsWith('/api/diff') ? {file:path,ops:[{id:'target',diff:'+older'},{id:'latest',diff:'+newer'}]} : {content:'newer'};
  };
  UI.nav.open('session:item', {route:{name:'session.diff',sid:'s',value:ref,id:'target'}});
  for (let i=0; i<12; i++) await Promise.resolve();
  console.log('===ROUTE_TEARDOWN===' + JSON.stringify(out));
})().catch(e => { console.error(e); process.exitCode=1; });
""", register=True)
        self.assertEqual(result["urls"], ["/api/diff?id=s&ref=abcdef0123456789", "/api/file?id=s&ref=abcdef0123456789"])
        self.assertEqual(result["dialog"], ["file-diff", "+older", True])
