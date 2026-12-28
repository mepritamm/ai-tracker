"""Leg 3 of the real-path deep-link plan: dialog routes.

Drives the real assembled bundle under Node (same fake-DOM harness as
``test_ui_routes``) through ``CR.boot.renderRoute`` for every dialog route:
the parent is drawn, the dialog opens with the route, the URL stays, and
closing a deep-linked dialog replaces to its parent. Stale refs/indexes show
the registered ``DL-`` code and are reported once.

Python-side source assertions pin the security rule: no dialog route is built
from a filesystem path.
"""
import json
import os
import re
import unittest

from tests import _websrc
from tests.test_cr_rail_cap_and_selection import (
    _DOM_MID,
    _HAS_NODE,
    _dom_preamble,
    _extract_marker_json,
    _run_node,
)
from tests.test_ui_routes import _PRE as _ROUTE_PRE, _bundle_js

_SESSION = {
    "id": "abc",
    "now": 1700000000,
    "mtime": 1700000000,
    "meta": {"title": "T", "cwd": "/tmp", "model": "claude", "entrypoint": "cli"},
    "counts": {"done": 0, "todos": 0, "created": 0, "edited": 0, "read": 0,
               "commits": 0, "tests": 0, "tests_failed": 0, "errors": 0},
    "files": [{"path": "/tmp/a.txt", "ref": "0123456789abcdef",
                "last": "2023-11-14T00:00:00Z", "ops": 1}],
    "reads": [],
    "commands": [{"id": "c1", "cmd": "ls", "ok": True,
                  "t": "2023-11-14T00:00:00Z", "kind": "bash"}],
    "commits": [], "tests": [],
    "requests": [{"t": "2023-11-14T00:00:00Z", "text": "prompt"}],
    "agents": [],
    "agents_bg": [{"aid": "a1", "id": "a1", "task": "agent",
                   "running": False, "ts": "2023-11-14T00:00:00Z", "tools": 0}],
    "agent_sessions": [],
    "shells": [{"id": "s1", "cmd": "sleep 1", "running": False,
                "ts": "2023-11-14T00:00:00Z"}],
    "narrative": [{"t": "2023-11-14T00:00:00Z", "text": "hello"}],
    "todos": [{"content": "task", "status": "pending"}],
    "decisions": [],
    "images": [{"ref": "123:0", "t": "2023-11-14T00:00:00Z",
                "media": "image/png", "bytes": 10, "from": "user"}],
    "artifacts": [{"slug": "x", "title": "X", "url": "https://example.com"}],
    "prs": [], "links": [], "notes": [],
    "plan": {"ref": "fedcba9876543210", "title": "P", "body": "# P",
             "revisions": [{"n": 1, "t": "2023-11-14T00:00:00Z", "tool": "Write",
                           "by": "agent", "added": 1, "removed": 0, "has_body": True}],
             "updated_at": 1700000000},
    "cost": {"basis": "estimated", "total_usd": 1.0},
    "usage_mix": None,
    "tokens": {"in": 0, "out": 0},
    "context_series": [],
    "headline": {},
    "overview": {},
    "mcp": {},
}

_FAKE_FETCH = r"""
window.__SESSION__ = __SESSION_JSON__;
window.__reports = [];
window.__posts = [];
function __resp(obj, status) {
  status = status || 200;
  return Promise.resolve({
    ok: status >= 200 && status < 300, status: status,
    json: function () { return Promise.resolve(obj); },
    text: function () { return Promise.resolve(JSON.stringify(obj)); },
    headers: { get: function () { return null; } }
  });
}
function __fakeFetch(url, opts) {
  var u = String(url || '');
  if (opts && opts.method && opts.method !== 'GET') window.__posts.push({ url: u, body: opts.body });
  if (u.indexOf('/api/session?') === 0) return __resp(window.__session);
  if (u.indexOf('/api/list') === 0) return __resp([{ id: 'abc', title: 'T', project: 'p', mtime: 1 }]);
  if (u.indexOf('/api/flags') === 0) return __resp([]);
  if (u.indexOf('/api/deeplink-errors') === 0) return __resp({ errors: [], total: 0 });
  if (u.indexOf('/api/deeplink-error') === 0) return __resp({ ok: true });
  if (u.indexOf('/api/diff?') === 0) return __resp({ ops: [], file: '/tmp/a.txt' });
  if (u.indexOf('/api/file?') === 0) return __resp({ content: 'hello' });
  if (u.indexOf('/api/output?') === 0) return __resp({ cmd: 'ls', out: '' });
  if (u.indexOf('/api/agent?') === 0) return __resp({ narration: 'n', tools: 0, running: false });
  if (u.indexOf('/api/shell?') === 0) return __resp({ cmd: 'sleep 1', out: '' });
  if (u.indexOf('/api/narration?') === 0) return __resp({ items: [], total: 0 });
  if (u.indexOf('/api/lineage?') === 0) return __resp({ nodes: [{ id: 'abc', title: 'T' }], edges: [] });
  if (u.indexOf('/api/plan?') === 0) return __resp({ body: '# P', diff: '' });
  if (u.indexOf('/api/term/list') === 0) return __resp({ terminals: [{ tty: 'ttys000', cmd: 'claude', cwd: '/tmp', started: 1, session: 'abc', mode: 'resume' }], max: 4 });
  if (u.indexOf('/api/term/cwds') === 0) return __resp({ cwds: [] });
  if (u.indexOf('/api/pending/item') === 0) {
    if (u.indexOf('id=p1') >= 0) return __resp({ title: 'P', when: '', md: 'body', resume: {}, sessions: [] });
    return __resp({ error: 'gone' }, 404);
  }
  if (u.indexOf('/api/pending') === 0) return __resp({ card: { title: 'Pending', summary: '' }, items: [{ id: 'p1', label: 'P' }], tmp: [] });
  if (u.indexOf('/api/config') === 0) return __resp({ UI_VIEW: { value: 'classic', overridden: false } });
  if (u.indexOf('/api/models') === 0) return __resp({});
  if (u.indexOf('/api/help') === 0) return __resp({});
  return __resp({});
}
window.fetch = __fakeFetch;
global.fetch = __fakeFetch;
function FakeEventSource(url) { this.url = url; this.readyState = 0; FakeEventSource.last = this; }
FakeEventSource.prototype.close = function () { this.readyState = 2; };
FakeEventSource.prototype.addEventListener = function () {};
window.EventSource = FakeEventSource;
global.EventSource = FakeEventSource;
function FakeMutationObserver() {}
FakeMutationObserver.prototype.observe = function () {};
FakeMutationObserver.prototype.disconnect = function () {};
window.MutationObserver = FakeMutationObserver;
global.MutationObserver = FakeMutationObserver;
"""

_DIALOG_PRE = _ROUTE_PRE + """
// The shared preamble makes window.setTimeout a no-op; this harness needs
// real timers for the router's polling waits and the async dialog opens.
var __nodeTimers = require('timers');
window.setTimeout = function (fn, ms) { return __nodeTimers.setTimeout(fn, ms || 0); };
window.clearTimeout = function (id) { return __nodeTimers.clearTimeout(id); };
// Minimal page chrome app.js's pick()/track() expect: #sid, main and .app.
var __sidEl = makeReal('input'); __sidEl.id = 'sid'; docBody.appendChild(__sidEl);
var __mainEl = makeReal('main'); docBody.appendChild(__mainEl);
var __appEl = makeReal('div'); __appEl.className = 'app'; docBody.appendChild(__appEl);
// The shared classic overlays are markup in index.html in a real page; the
// fake DOM does not parse HTML, so create the ids the dialogs write into.
['msgmodal', 'msgtitle', 'msgwhen', 'msgbody', 'msgnav',
 'diffmodal', 'diffbody', 'diffname', 'diffpath', 'diffnav', 'diffmd', 'diffall',
 'image-gallery', 'job-gateway'].forEach(function (id) {
  var el = makeReal('div'); el.id = id; docBody.appendChild(el);
});
var __origQS = document.querySelector;
document.querySelector = function (sel) {
  if (sel === 'main') return __mainEl;
  if (sel === '.app') return __appEl;
  return __origQS(sel);
};
// PlanReader creates its own overlay and expects a real "not found" for it
// (the shared fake returns the inert dummy for every unknown id).
var __origGetById = document.getElementById;
document.getElementById = function (id) {
  if (id === 'planwide-modal' || id === 'planwidebody' || id === 'planwidetitle' ||
      id === 'planwidemeta' || id === 'planwidetabs') {
    return _idRegistry[id] || null;
  }
  return __origGetById(id);
};
""" + _FAKE_FETCH.replace("__SESSION_JSON__", json.dumps(_SESSION))

_DIALOG_TAIL = r"""
function __flush(ms) {
  return new Promise(function (resolve) { setTimeout(resolve, ms || 0); });
}
function __text(node) {
  var out = [];
  (function walk(n) {
    if (!n) return;
    if (n.tagName === '#TEXT') { out.push(n.textContent || ''); return; }
    (n._children || []).forEach(walk);
  })(node);
  return out.join('');
}
function __routeOf(url) {
  var qi = url.indexOf('?');
  return UI.route.parse(qi < 0 ? url : url.slice(0, qi), qi < 0 ? '' : url.slice(qi));
}
async function __go(url) {
  var route = __routeOf(url);
  // replace: a deep link has no app-pushed entry, so closing its dialog must
  // replace to the parent (not history.back()).
  UI.route.go(route, { replace: true });
  await __flush(220);
  return route;
}
function __closeTop() {
  var layer = UI.modals.front();
  if (layer && typeof layer.close === 'function') layer.close();
}
function __reset() {
  try { UI.modals.closeAll(); } catch (e) {}
  if (typeof closeMsg === 'function') closeMsg();
  if (typeof closeDiff === 'function') closeDiff();
  window.__reports = [];
  window.__posts = [];
}
(async function () {
  var out = {};
  window.__session = JSON.parse(JSON.stringify(window.__SESSION__));
  UI.route.report = function (code, kind, opts) {
    window.__reports.push({ code: code, kind: kind, opts: opts || {} });
  };
  // CR's buildRoots() mounts into this; without it the fake getElementById
  // returns the inert dummy and the view modules cannot mount.
  var __nextRoot = makeReal('div');
  __nextRoot.id = 'nextRoot';
  docBody.appendChild(__nextRoot);
  window.localStorage.setItem('tracker.ui', 'classic');
  // Let ext_cr_boot's deferred init register the route renderer.
  await __flush(60);

  // ---- session dialog routes: open, URL kept, close -> parent --------------
  var cases = [
    ['diff', '/session/abc/diff/0123456789abcdef', 'session.diff'],
    ['cmd', '/session/abc/cmd/c1', 'session.cmd'],
    ['agent', '/session/abc/agent/a1', 'session.agent'],
    ['shell', '/session/abc/shell/s1', 'session.shell'],
    ['msg', '/session/abc/msg/n0', 'session.msg'],
    ['prompt', '/session/abc/prompt/0', 'session.prompt'],
    ['task', '/session/abc/task/0', 'session.task'],
    ['plan', '/session/abc/plan/fedcba9876543210', 'session.plan'],
    ['artifacts', '/session/abc/artifacts', 'session.artifacts'],
    ['agents', '/session/abc/agents', 'session.agents'],
    ['diagram', '/session/abc/diagram/0', 'session.diagram'],
    ['lineage', '/session/abc/lineage', 'session.lineage'],
    ['image', '/session/abc/image/123:0', 'session.image'],
    ['cost', '/session/abc/cost', 'session.cost'],
    ['rename', '/session/abc/rename', 'session.rename'],
    ['model', '/session/abc/model', 'session.model'],
    ['effort', '/session/abc/effort', 'session.effort'],
    ['run', '/session/abc/run/job1', 'session.run']
  ];
  out.dialogs = [];
  for (var i = 0; i < cases.length; i++) {
    var c = cases[i];
    __reset();
    await __go(c[1]);
    var front = UI.modals.front();
    var name = front && front.route && front.route.name;
    var path = window.location.pathname;
    __closeTop();
    await __flush(20);
    out.dialogs.push({ key: c[0], expect: c[2], name: name,
      kept: path === UI.route.format(__routeOf(c[1])).split('?')[0],
      afterClose: window.location.pathname });
  }

  // ---- global dialog routes ----------------------------------------------
  // CR mode: the classic launcher's picker assumes a real .app drawer, which
  // this fake DOM intentionally does not model.
  window.localStorage.setItem('tracker.ui', 'next');
  var globals = [
    ['flags', '/flags', 'flags'],
    ['terminals', '/terminals', 'terminals'],
    ['term', '/term/ttys000', 'term'],
    ['new', '/new', 'new'],
    ['new.folder', '/new/folder', 'new.folder'],
    ['pending', '/pending', 'pending'],
    ['pending.item', '/pending/p1', 'pending.item'],
    ['config.catalog', '/config/Models/catalog', 'config.catalog']
  ];
  out.globals = [];
  for (var g = 0; g < globals.length; g++) {
    var gc = globals[g];
    __reset();
    await __go(gc[1]);
    var gf = UI.modals.front();
    out.globals.push({ key: gc[0], name: gf && gf.route && gf.route.name,
      kept: window.location.pathname === UI.route.format(__routeOf(gc[1])).split('?')[0] });
  }

  // ---- stale ids: the registered code shows and is reported once ---------
  __reset();
  await __go('/session/abc/diff/deadbeefdeadbeef');
  out.staleDiff = { text: __text(UI.modals.front() && UI.modals.front().el),
    reports: window.__reports.map(function (r) { return r.code; }) };

  __reset();
  await __go('/session/abc/prompt/9');
  out.stalePrompt = { text: __text(document.getElementById('msgbody')),
    reports: window.__reports.map(function (r) { return r.code; }) };

  __reset();
  await __go('/session/abc/task/9');
  out.staleTask = { text: __text(document.getElementById('msgbody')),
    reports: window.__reports.map(function (r) { return r.code; }) };

  __reset();
  await __go('/session/abc/plan/0000000000000000');
  out.stalePlan = { text: __text(UI.modals.front() && UI.modals.front().el),
    reports: window.__reports.map(function (r) { return r.code; }) };

  __reset();
  await __go('/session/abc/plan/fedcba9876543210?rev=99');
  out.staleRev = { text: __text(document.getElementById('planwidebody')),
    reports: window.__reports.map(function (r) { return r.code; }) };

  __reset();
  await __go('/term/tty-missing');
  out.staleTerm = { text: __text(UI.modals.front() && UI.modals.front().el),
    reports: window.__reports.map(function (r) { return r.code; }) };

  __reset();
  await __go('/pending/nope');
  out.stalePending = { text: __text(document.getElementById('msgbody')),
    reports: window.__reports.map(function (r) { return r.code; }) };

  // A deep-linked run whose job is gone: the stream 404 closes, DL-ENDED.
  __reset();
  await __go('/session/abc/run/job-gone');
  var es = FakeEventSource.last;
  if (es) { es.readyState = 2; if (es.onerror) es.onerror(); }
  await __flush(20);
  out.staleRun = { text: __text(UI.modals.front() && UI.modals.front().el),
    reports: window.__reports.map(function (r) { return r.code; }) };

  // ---- in-app open pushes, close goes back -------------------------------
  __reset();
  window.history.back = function () { window.__back = (window.__back || 0) + 1; };
  window.__back = 0;
  await __go('/session/abc');
  openReq(0);
  await __flush(20);
  out.inApp = { path: window.location.pathname,
    route: UI.modals.front() && UI.modals.front().route && UI.modals.front().route.name };
  __closeTop();
  await __flush(20);
  out.inApp.back = window.__back;

  // No action dialog ran its action from a deep link.
  out.posts = window.__posts.map(function (p) { return p.url; });

  console.log('===DIALOG_ROUTES===' + JSON.stringify(out));
})().catch(function (e) {
  console.log('===DIALOG_ROUTES===' + JSON.stringify({ error: String(e && e.stack || e) }));
});
"""


def _run_dialog_routes():
    script = "\n".join([_dom_preamble(), _DIALOG_PRE, _bundle_js(), _DOM_MID, _DIALOG_TAIL])
    rc, stdout, stderr = _run_node(script, timeout=120)
    if rc != 0:
        raise AssertionError("dialog-routes harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===DIALOG_ROUTES===")


@unittest.skipUnless(_HAS_NODE, "node not installed")
class UiDialogRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_dialog_routes()

    def test_every_session_dialog_route_opens_and_closes_to_parent(self):
        self.assertIn("dialogs", self.out)
        for row in self.out["dialogs"]:
            with self.subTest(dialog=row["key"]):
                self.assertEqual(row["name"], row["expect"])
                self.assertTrue(row["kept"], row)
                self.assertEqual(row["afterClose"], "/session/abc")

    def test_global_dialog_routes_open(self):
        for row in self.out["globals"]:
            with self.subTest(dialog=row["key"]):
                self.assertEqual(row["name"], row["key"])
                self.assertTrue(row["kept"], row)

    def test_stale_refs_and_indexes_show_the_registered_code(self):
        self.assertIn("DL-FILE", self.out["staleDiff"]["text"])
        self.assertIn("DL-FILE", self.out["staleDiff"]["reports"])
        self.assertIn("DL-MOVED", self.out["stalePrompt"]["text"])
        self.assertIn("DL-MOVED", self.out["stalePrompt"]["reports"])
        self.assertIn("DL-MOVED", self.out["staleTask"]["text"])
        self.assertIn("DL-PLAN", self.out["stalePlan"]["text"])
        self.assertIn("DL-REV", self.out["staleRev"]["text"])
        self.assertIn("DL-ENDED", self.out["staleTerm"]["text"])
        self.assertIn("DL-PENDING", self.out["stalePending"]["text"])
        self.assertIn("DL-ENDED", self.out["staleRun"]["text"])

    def test_in_app_open_pushes_and_close_goes_back(self):
        self.assertEqual(self.out["inApp"]["path"], "/session/abc/prompt/0")
        self.assertEqual(self.out["inApp"]["route"], "session.prompt")
        self.assertGreaterEqual(self.out["inApp"]["back"], 1)

    def test_deep_links_do_not_run_actions(self):
        for url in self.out["posts"]:
            self.assertNotIn("/api/title", url)
            self.assertNotIn("/api/term/inject", url)
            self.assertNotIn("/api/term/run", url)
            self.assertNotIn("/api/term/pty", url)


class DialogRouteSourceTests(unittest.TestCase):
    def test_no_dialog_route_is_built_from_a_filesystem_path(self):
        offenders = []
        for name in sorted(os.listdir(_websrc.WEB)):
            if not name.endswith(".js"):
                continue
            for line in _websrc.read(name).splitlines():
                if "route:" in line and "session." in line and "path" in line:
                    offenders.append((name, line.strip()))
        self.assertEqual(offenders, [])

    def test_dialog_routes_use_refs_not_paths(self):
        src = _websrc.read("ext_cr_boot.js")
        self.assertIn("plan.ref !== pref", src)
        self.assertNotIn("value: f.path", src)
        self.assertNotIn("value: plan.path", src)
        detail = _websrc.read("ext_cr_detail.js")
        self.assertIn('name: "session.diff", sid: sid, value: t.getAttribute("data-ref")', detail)
        shared = _websrc.read("shared.js")
        self.assertIn('name:"session.diff",sid:cur,value:f.ref', shared)
        self.assertIn('name:"session.plan",sid:sid,value:plan.ref', shared)


if __name__ == "__main__":
    unittest.main()