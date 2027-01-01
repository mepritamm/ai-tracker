"""Step 6 unit half: the session search results widget (web/session_search.js).

Runs the real widget source in the tests/_tsplit_dom.py fake DOM, with stub
view openers, a stub /api/thinking and a stub UI.nav.has, so every assertion
exercises the shipped code. R2-R4, R5's row half and R11's unit half live
here; the both-views/standalone halves are assembled runs at step 11.
"""
import json
import os
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
sys.path.insert(0, _ROOT)

from tests import _tsplit_dom as dom  # noqa: E402

WEB = os.path.join(_ROOT, "bob", "web")
HAS_NODE = dom.HAS_NODE


def _read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as fh:
        return fh.read()


def _extras(shared_src, app_src, widget_src):
    return "\n".join([
        dom.FAKE_DOM,
        r"""
var _byId = {};
document.getElementById = function (id) {
  if (!_byId[id]) { var e = new El('div'); e.id = String(id); _byId[id] = e; }
  return _byId[id];
};
document.createTextNode = function (t) {
  var e = new El('#text'); e.nodeType = 3; e._text = String(t); return e;
};
var __navHas = {};
var __navOpened = [];
var __opened = [];
var __handlers = [];
var __calls = [];
UI = window.UI = {
  nav: {
    has: function (t) { return __navHas[t] === true; },
    on: function () { return function () {}; },
    open: function (t, a) { __navOpened.push({target: t, args: a}); return true; }
  },
  chip: function (text) {
    var e = document.createElement('span'); e.className = 'ui-chip';
    e.textContent = String(text); return e;
  }
};
function $(id) { return document.getElementById(id); }
var curModal = null;
function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}
function tago(t) { return t == null ? '' : ('t' + String(t)); }
function _explainSid() { return ''; }
function openText(title, when, text, opts) {
  __opened.push({kind: 'text', title: title, when: when, text: text, opts: opts || {}});
  var w = document.getElementById('msgwhen');
  if (w) w.textContent = when || '';
  _popupGotoSet(opts && opts.goto);
  return true;
}
function openCall(id, opts) {
  __opened.push({kind: 'call', id: id, opts: opts || {}});
  return Promise.resolve(true);
}
var __decisionSeen = null;
function decisionMd(d) { __decisionSeen = d; return 'DECISION-MD'; }
fetch = function (url, opts) {
  __calls.push(url);
  for (var i = 0; i < __handlers.length; i++) {
    if (__handlers[i].test(url)) {
      var h = __handlers.splice(i, 1)[0];
      return h.promise;
    }
  }
  return Promise.reject(new Error('unexpected fetch ' + url));
};
""",
        dom.extract(shared_src, "_navHas"),
        dom.extract(shared_src, "_gotoTarget"),
        dom.extract(shared_src, "_popupGotoSet"),
        dom.extract(app_src, "_setNav"),
        dom.extract(app_src, "navModal"),
        widget_src,
    ])


PRELUDE = r"""
var host = document.createElement('div');
function viewOf(d) {
  return {
    detail: function () { return d || {}; },
    openFile: function (row) { __opened.push({kind: 'viewFile', row: row}); },
    openCommand: function (row) { __opened.push({kind: 'viewCommand', row: row}); }
  };
}
function waitFetch(test) {
  var d = {};
  var p = new Promise(function (res, rej) { d.res = res; d.rej = rej; });
  __handlers.push({test: test, promise: p});
  return d;
}
function ok(body) { return {ok: true, status: 200, json: function () { return Promise.resolve(body); }}; }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function findByClass(root, cls) {
  var out = [];
  (function walk(n) {
    if (!n || !n.children) return;
    for (var i = 0; i < n.children.length; i++) {
      var c = n.children[i];
      if (String(c.className || '').split(/\s+/).indexOf(cls) >= 0) out.push(c);
      walk(c);
    }
  })(root);
  return out;
}
function findTag(root, tag) {
  var out = [];
  (function walk(n) {
    if (!n || !n.children) return;
    for (var i = 0; i < n.children.length; i++) {
      var c = n.children[i];
      if (String(c.tagName).toUpperCase() === tag) out.push(c);
      walk(c);
    }
  })(root);
  return out;
}
function listText(root) {
  var l = findByClass(root, 'ss-results')[0];
  return l ? l.textContent : '';
}
function noticeText(root) {
  var n = findByClass(root, 'ss-notice')[0];
  return n ? n.textContent : '';
}
function statusText(root) {
  var s = findByClass(root, 'ss-status')[0];
  return s ? s.textContent : '';
}
function click(el) { dispatch(el, 'click'); }
"""


def _run(body):
    widget = _read("session_search.js")
    script = _extras(_read("shared.js"), _read("app.js"), widget) + "\n" + PRELUDE + \
        "\n(async function () {\nvar out = {};\ntry {\n" + body + \
        "\n} catch (e) { out.__err = String(e && e.stack || e); }\n" + \
        "console.log('OUT:' + JSON.stringify(out));\n})();\n"
    return dom.run(script)


def _run_checked(body):
    out = _run(body)
    if "__err" in out:
        raise AssertionError("probe threw: " + out["__err"])
    return out


@unittest.skipUnless(HAS_NODE, "node not on PATH")
class SessionSearchWidgetTests(unittest.TestCase):

    def test_r2_show_more_progress_pause_and_failed_slice(self):
        out = _run_checked(r"""
var p1 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var s1 = waitFetch(function (u) { return u.indexOf('deep=1') >= 0 && /cursor=$/.test(u); });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'hello');
await sleep(220);
p1.res(ok({q: 'hello', total: 2, deep: true, hits: [
  {kind: 'prompt', text: 'alpha', snippet: 'alpha', key: 'k1', t: 1},
  {kind: 'narration', text: 'beta', snippet: 'beta', key: 'k2', t: 2}
]}));
await sleep(20);
var s2 = waitFetch(function (u) { return u.indexOf('cursor=a%3A1%3A0') >= 0; });
var items1 = [];
for (var i = 0; i < 38; i++) items1.push({kind: 'command', text: 'c' + i, snippet: 'c' + i, key: 'c' + i, id: 'id' + i, t: i});
s1.res(ok({items: items1, cursor: 'a:1:0', share: 0.42, skipped: 2, thinking_hidden: 0}));
await sleep(20);
out.progress = statusText(host);
var items2 = [];
for (var j = 0; j < 272; j++) items2.push({kind: 'command', text: 'd' + j, snippet: 'd' + j, key: 'd' + j, id: 'jd' + j, t: j});
s2.res(ok({items: items2, cursor: '', share: 1, skipped: 0, missed: 1, thinking_hidden: 3}));
await p;
out.more = findByClass(host, 'ss-more').map(function (b) { return b.textContent; });
out.count = findByClass(host, 'ss-count').map(function (b) { return b.textContent; });
out.notice = noticeText(host);
out.rows = findByClass(host, 'ss-row').length;

// A quick response may report more matches than it delivered.
var limited = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var capped = SessionSearch.run('s1', 'limited');
await sleep(220);
limited.res(ok({total: 55, deep: false, hits: items1}));
await capped;
out.limited = host.textContent;

// --- the 1,000 pause, then Keep searching ---
var big1 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var big2 = waitFetch(function (u) { return u.indexOf('deep=1') >= 0; });
SessionSearch.mount(host, viewOf({}));
var p2 = SessionSearch.run('s1', 'big');
await sleep(220);
big1.res(ok({q: 'big', total: 0, deep: true, hits: []}));
await sleep(20);
var big = [];
for (var k = 0; k < 1000; k++) big.push({kind: 'command', text: 'b' + k, snippet: 'b' + k, key: 'b' + k, id: 'ib' + k});
big2.res(ok({items: big, cursor: 'a:9:0', share: 0.5}));
await sleep(20);
out.pause = noticeText(host);
out.keep = findByClass(host, 'ss-keep').length;
// Keep searching resumes at the stored cursor
var resumeReq = waitFetch(function (u) { return u.indexOf('cursor=a%3A9%3A0') >= 0; });
click(findByClass(host, 'ss-keep')[0]);
await sleep(20);
var afterResume = waitFetch(function (u) { return u.indexOf('cursor=a%3A10%3A0') >= 0; });
resumeReq.res(ok({items: big.slice(0, 200).map(r => ({...r, id:'next-'+r.id})), cursor:'a:10:0', share:0.8}));
await sleep(20);
out.reachedNext = __calls.some(u => u.includes('cursor=a%3A10%3A0'));
afterResume.res(ok({items: big.slice(200, 401).map(r => ({...r, id:'last-'+r.id})), cursor:'', share:1}));
await sleep(20);
out.afterKeep = noticeText(host);
out.afterCount = findByClass(host, 'ss-count')[0].textContent;
var repeat1 = waitFetch(u => !u.includes('deep='));
var repeat2 = waitFetch(u => u.includes('deep=1'));
var repeat = SessionSearch.run('s1','repeat');
await sleep(220);
repeat1.res(ok({total:0,deep:true,hits:[]}));
repeat2.res(ok({items:big,cursor:'again',share:0.5}));
await sleep(20);
out.nextQueryPauses = findByClass(host, 'ss-keep').length;

// --- a failed slice, then Try again ---
SessionSearch.mount(host, viewOf({}));
var fail1 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var bad = waitFetch(function (u) { return u.indexOf('deep=1') >= 0; });
var p3 = SessionSearch.run('s1', 'fail');
await sleep(220);
fail1.res(ok({q: 'fail', total: 0, deep: true, hits: []}));
await sleep(20);
bad.rej(new Error('boom'));
await sleep(20);
out.failed = noticeText(host);
out.retry = findByClass(host, 'ss-retry').length;
var good = waitFetch(function (u) { return u.indexOf('deep=1') >= 0; });
click(findByClass(host, 'ss-retry')[0]);
await sleep(20);
good.res(ok({items: [], cursor: '', share: 1}));
await p3;
out.recovered = findByClass(host, 'ss-retry').length;
""")
        self.assertIn("Searching the full log\u2026 42%", out["progress"])
        self.assertEqual(out["more"], ["Show 40 more"])
        self.assertIn("40 of 312", out["count"])
        self.assertEqual(out["rows"], 40)
        self.assertIn("This session changed while searching. Search again to include the changes.", out["notice"])
        self.assertIn("2 very long entries weren\u2019t searched.", out["notice"])
        self.assertIn("3 thinking blocks in this session have no readable text", out["notice"])
        self.assertIn("Found 1,000 results so far. Add a word to narrow, or keep searching.", out["pause"])
        self.assertEqual(out["keep"], 1)
        self.assertIn("38 of 55 quick results available", out["limited"])
        self.assertTrue(out["reachedNext"], "continuing paused again before the last page")
        self.assertNotIn("keep searching", out["afterKeep"])
        self.assertEqual(out["afterCount"], "40 of 1,401")
        self.assertEqual(out["nextQueryPauses"], 1)
        self.assertIn("Couldn\u2019t search the rest of this session", out["failed"])
        self.assertEqual(out["retry"], 1)
        self.assertEqual(out["recovered"], 0, "Try again did not clear the failure")

    def test_r3_newer_query_stops_older_scan_and_session_switch_clears(self):
        out = _run_checked(r"""
var a1 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var stale = waitFetch(function (u) { return u.indexOf('deep=1') >= 0; });
SessionSearch.mount(host, viewOf({}));
var pA = SessionSearch.run('s1', 'alpha');
await sleep(220);
a1.res(ok({q: 'alpha', total: 1, deep: true, hits: [
  {kind: 'prompt', text: 'ALPHAHIT', snippet: 'ALPHAHIT', key: 'a1'}
]}));
await sleep(20);
var b1 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var pB = SessionSearch.run('s2', 'beta');
await sleep(10);
out.cleared = listText(host);
out.staleSettled = await pA.then(function () { return true; });
b1.res(ok({q: 'beta', total: 1, hits: [
  {kind: 'prompt', text: 'BETAHIT', snippet: 'BETAHIT'}
]}));
await pB;
// The superseded scan resolves late; it must not paint into the new query.
stale.res(ok({items: [{kind: 'command', text: 'ALPHAOLD', snippet: 'ALPHAOLD', key: 'z1', id: 'z1'}], cursor: ''}));
await sleep(20);
out.final = listText(host);
out.remote = noticeText(host);
out.calls = __calls.length;
""")
        self.assertNotIn("ALPHAHIT", out["cleared"], "a new session must clear the old results")
        self.assertNotIn("ALPHAHIT", out["final"])
        self.assertNotIn("ALPHAOLD", out["final"], "a stale scan painted after a newer query")
        self.assertIn("BETAHIT", out["final"])
        self.assertIn("works only on the machine running Bob", out["remote"])

    def test_r4_prev_next_follows_only_popup_results(self):
        out = _run_checked(r"""
__navHas['session:item'] = true;
__navHas['session:message'] = true;
var f4 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({agents_bg: [{aid: 'a1'}]}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
f4.res(ok({q: 'q', total: 4, deep: false, notice: 'provider',
  hits: [
    {kind: 'prompt', text: 'P1', snippet: 'P1', key: 'k1'},
    {kind: 'narration', agent: 'a1', text: 'A', snippet: 'A', key: 'ka'},
    {kind: 'file', text: 'F', snippet: 'F', key: 'kf', route: {name: 'session.diff', value: '0123456789abcdef'}},
    {kind: 'command', id: 'toolu_9', text: 'ls -l', snippet: 'ls -l', key: 'kc'}
  ]}));
await p;
var rows = findByClass(host, 'ss-row');
dispatch(rows[0], 'click');
out.nav1 = document.getElementById('msgnav').textContent;
out.popup1 = __opened[__opened.length - 1].kind;
navModal(1);
out.nav2 = document.getElementById('msgnav').textContent;
out.popup2 = __opened[__opened.length - 1];
// an agent row opens the map, not the popup, and never enters the counter
__opened = [];
dispatch(findByClass(host, 'ss-row')[1], 'click');
out.agentNav = __navOpened[__navOpened.length - 1];
out.agentPopup = __opened.length;
// a diff row opens the route target, not the popup
dispatch(findByClass(host, 'ss-row')[2], 'click');
out.routeNav = __navOpened[__navOpened.length - 1];
out.routePopup = __opened.length;
""")
        self.assertEqual(out["nav1"], "1 / 2")
        self.assertEqual(out["nav2"], "2 / 2")
        self.assertEqual(out["popup1"], "text")
        self.assertEqual(out["popup2"]["kind"], "call")
        self.assertEqual(out["popup2"]["id"], "toolu_9")
        self.assertEqual(out["agentPopup"], 0, "an agent result entered the popup nav")
        self.assertEqual(out["routePopup"], 0, "a diff result entered the popup nav")
        self.assertEqual(out["agentNav"]["target"], "session:item")
        self.assertEqual(out["agentNav"]["args"]["route"]["name"], "session.agents")
        self.assertEqual(out["agentNav"]["args"]["focus"], "a1")
        self.assertEqual(out["routeNav"]["args"]["route"]["name"], "session.diff")

    def test_f_route_id_forwarded_to_route_opener(self):
        out = _run_checked(r"""
__navHas['session:item'] = true;
var f6 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
f6.res(ok({q: 'q', total: 2, deep: false, notice: 'provider',
  hits: [
    {kind: 'edit', id: 'toolu_edit1', text: 'bob/x.py', snippet: 'bob/x.py', key: 'ke',
     route: {name: 'session.diff', value: '0123456789abcdef'}},
    {kind: 'file', text: 'F', snippet: 'F', key: 'kf', route: {name: 'session.diff', value: 'fedcba9876543210'}}
  ]}));
await p;
dispatch(findByClass(host, 'ss-row')[0], 'click');
out.withId = __navOpened[__navOpened.length - 1];
dispatch(findByClass(host, 'ss-row')[1], 'click');
out.noId = __navOpened[__navOpened.length - 1];
""")
        self.assertEqual(out["withId"]["args"]["route"]["name"], "session.diff")
        self.assertEqual(out["withId"]["args"]["route"]["value"], "0123456789abcdef")
        self.assertEqual(out["withId"]["args"]["route"]["sid"], "s1")
        self.assertEqual(out["withId"]["args"]["route"].get("id"), "toolu_edit1")
        self.assertEqual(out["noId"]["args"], {"route": {"name": "session.diff", "sid": "s1",
                                                         "value": "fedcba9876543210"}})
        self.assertNotIn("id", out["noId"]["args"]["route"])

    def test_f_full_opener_owner_row_requests_full_legacy_does_not(self):
        out = _run_checked(r"""
var f7 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({commands: [{cmd: 'legacy cmd'}]}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
f7.res(ok({q: 'q', total: 2, deep: true, hits: [
  {kind: 'command', id: 'toolu_c1', text: 'ls -l', snippet: 'ls -l', key: 'kc1', t: 1},
  {kind: 'command', text: 'legacy cmd', snippet: 'legacy cmd'}
]}));
await p;
var rows = findByClass(host, 'ss-row');
dispatch(rows[0], 'click');
out.owner = __opened[__opened.length - 1];
dispatch(rows[1], 'click');
out.last = __opened[__opened.length - 1];
out.calls = __opened.filter(function (o) { return o.kind === 'call'; });
""")
        self.assertEqual(out["owner"]["kind"], "call")
        self.assertEqual(out["owner"]["id"], "toolu_c1")
        self.assertIs(out["owner"]["opts"].get("full"), True,
                      "an owner row's open did not request the full response")
        # the legacy opener never takes the call path, so it can never ask for full=1
        self.assertEqual(out["last"]["kind"], "viewCommand")
        self.assertEqual(len(out["calls"]), 1, "a legacy row opened through openCall")
        self.assertIsNot(out["calls"][0]["id"], "legacy cmd")

    def test_r5_row_keeps_html_as_text(self):
        out = _run_checked(r"""
SessionSearch.mount(host, viewOf({}));
var f5 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
var p = SessionSearch.run('s1', 'img');
await sleep(220);
f5.res(ok({q: 'img', total: 1, hits: [
  {kind: 'prompt', text: '<img src=x onerror=alert(1)> tail',
   snippet: '<img src=x onerror=alert(1)> tail', marks: [[0, 3]], key: 'k'}
]}));
await p;
out.tags = findTag(host, 'IMG').length;
out.text = listText(host);
""")
        self.assertEqual(out["tags"], 0, "a row rendered markup from the snippet")
        self.assertIn("<img src=x onerror=alert(1)> tail", out["text"])

    def test_r11_thinking_popup_chip_goto_and_notice(self):
        out = _run_checked(r"""
__navHas['session:item'] = true;
var f11 = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'think');
await sleep(220);
f11.res(ok({q: 'think', total: 1, deep: false, notice: 'p',
  hits: [{kind: 'thinking', snippet: 'reason', key: 'line1', ref: 'a1:10:0', agent: '', t: 5}]}));
await p;
var think = waitFetch(function (u) { return u.indexOf('/api/thinking') >= 0; });
dispatch(findByClass(host, 'ss-row')[0], 'click');
await sleep(10);
think.res(ok({text: 'secret <img src=x onerror=alert(1)>',
  t: 5, agent: 'a1', agent_name: 'Agent A', len: 999999,
  goto: {agent: 'a1', step: 's1'}}));
await sleep(20);
var last = __opened[__opened.length - 1];
out.title = last.title;
out.gotoKind = last.opts.goto && last.opts.goto.kind;
out.when = findByClass(document.getElementById('msgwhen'), 'ui-chip')
  .concat(findByClass(document.getElementById('msgwhen'), 'ss-think-who'))
  .map(function (e) { return e.textContent; });
out.bodyHasImgTag = String(document.getElementById('msgbody').innerHTML).indexOf('<img') >= 0;
out.bodyEscaped = String(document.getElementById('msgbody').innerHTML).indexOf('&lt;img') >= 0;
out.gotoShown = document.getElementById('msggoto').style.display === '';
out.cap = String(document.getElementById('msgbody').innerHTML).indexOf('Showing the first 35 of 999,999 characters.') >= 0;

// agent thinking with no session:item target hides Go to message
__navHas['session:item'] = false;
__navHas['session:message'] = true;
__opened = [];
var t2 = waitFetch(function (u) { return u.indexOf('/api/thinking') >= 0; });
dispatch(findByClass(host, 'ss-row')[0], 'click');
await sleep(10);
t2.res(ok({text: 'x', t: 6, agent: 'a1', goto: {agent: 'a1', step: 's2'}}));
await sleep(20);
out.agentNoItem = document.getElementById('msggoto').style.display;

// main-thread thinking uses session:message
var t3 = waitFetch(function (u) { return u.indexOf('/api/thinking') >= 0; });
dispatch(findByClass(host, 'ss-row')[0], 'click');
await sleep(10);
t3.res(ok({text: 'y', t: 7, goto: {kind: 'narration', key: 'r1'}}));
await sleep(20);
out.mainGoto = document.getElementById('msggoto').style.display;

// the notice shows the hidden count only when above zero
var f11b = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var q = SessionSearch.run('s1', 'hidden');
await sleep(220);
f11b.res(ok({q: 'hidden', total: 0, deep: false, hits: []}));
await q;
out.noNotice = noticeText(host);
""")
        self.assertEqual(out["title"], "Claude\u2019s thinking")
        self.assertEqual(out["gotoKind"], "agent")
        self.assertIn("Thinking", out["when"])
        self.assertIn("Agent A", out["when"])
        self.assertFalse(out["bodyHasImgTag"], "thinking text rendered as markup")
        self.assertTrue(out["bodyEscaped"])
        self.assertEqual(out["gotoShown"], True)
        self.assertTrue(out["cap"], "the over-cap notice is missing")
        self.assertEqual(out["agentNoItem"], "none", "Go to message showed with no session:item target")
        self.assertEqual(out["mainGoto"], "", "Go to message hidden where session:message exists")
        self.assertNotIn("thinking block", out["noNotice"])

    def test_remote_notice_when_no_deep_key(self):
        out = _run_checked(r"""
var fr = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
fr.res(ok({q: 'q', total: 1, hits: [
  {kind: 'command', text: 'ls', snippet: 'ls'}
]}));
await p;
out.notice = noticeText(host);
out.deepCalls = __calls.filter(function (u) { return u.indexOf('deep=1') >= 0; }).length;
""")
        self.assertIn("Searching everything in a session works only on the machine running Bob.",
                      out["notice"])
        self.assertEqual(out["deepCalls"], 0, "a remote page asked for pass 2")

    def test_provider_notice_when_deep_false(self):
        out = _run_checked(r"""
var fp = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
fp.res(ok({q: 'q', total: 0, deep: false,
  notice: 'For Auggie sessions, search covers what the session view shows. Command output and tool calls aren\u2019t searched.',
  hits: []}));
await p;
out.notice = noticeText(host);
out.deepCalls = __calls.filter(function (u) { return u.indexOf('deep=1') >= 0; }).length;
""")
        self.assertIn("For Auggie sessions, search covers what the session view shows", out["notice"])
        self.assertEqual(out["deepCalls"], 0)

    def test_legacy_hit_uses_view_openers(self):
        out = _run_checked(r"""
var v = viewOf({files: [{path: '/x.py', ref: '0123456789abcdef'}], commands: [{cmd: 'ls -l'}]});
var fl = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, v);
var p = SessionSearch.run('s1', 'q');
await sleep(220);
fl.res(ok({q: 'q', total: 2, hits: [
  {kind: 'file', text: '/x.py', snippet: '/x.py'},
  {kind: 'command', text: 'ls -l', snippet: 'ls -l'}
]}));
await p;
dispatch(findByClass(host, 'ss-row')[0], 'click');
dispatch(findByClass(host, 'ss-row')[1], 'click');
out.opened = __opened;
""")
        self.assertEqual(out["opened"][0]["kind"], "viewFile")
        self.assertEqual(out["opened"][0]["row"]["path"], "/x.py")
        self.assertEqual(out["opened"][1]["kind"], "viewCommand")
        self.assertEqual(out["opened"][1]["row"]["cmd"], "ls -l")

    def test_decision_object_opens_through_decision_md(self):
        out = _run_checked(r"""
var fd = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
fd.res(ok({q: 'q', total: 2, hits: [
  {kind: 'question', text: 'FALLBACK-ONE', snippet: 'FALLBACK-ONE', key: 'q1',
   decision: {open: true, questions: [{q: 'Which?'}]}},
  {kind: 'question', text: 'FALLBACK-TWO', snippet: 'FALLBACK-TWO', key: 'q2'}
]}));
await p;
var rows = findByClass(host, 'ss-row');
dispatch(rows[0], 'click');
out.one = __opened[__opened.length - 1].text;
out.seen = __decisionSeen && __decisionSeen.open;
dispatch(rows[1], 'click');
out.two = __opened[__opened.length - 1].text;
""")
        self.assertEqual(out["one"], "DECISION-MD")
        self.assertEqual(out["seen"], True)
        self.assertEqual(out["two"], "FALLBACK-TWO", "a hit without a decision must fall back to its text")

    def test_edit_without_diff_target_opens_call(self):
        out = _run_checked(r"""
var fe = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
fe.res(ok({q: 'q', total: 1, hits: [
  {kind: 'tool', id: 'toolu_edit', text: 'Edit foo.py', snippet: 'Edit foo.py', key: 'ke'}
]}));
await p;
dispatch(findByClass(host, 'ss-row')[0], 'click');
out.last = __opened[__opened.length - 1];
""")
        self.assertEqual(out["last"]["kind"], "call")
        self.assertEqual(out["last"]["id"], "toolu_edit")

    def test_thinking_busy_retries_without_opening_an_empty_popup(self):
        out = _run_checked(r"""
__navHas['session:item'] = true;
var fb = waitFetch(function (u) { return u.indexOf('deep=') < 0; });
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'think');
await sleep(220);
fb.res(ok({q: 'think', total: 1, deep: false, hits: [
  {kind: 'thinking', snippet: 'reason', key: 'line1', ref: ':5:0', t: 5}
]}));
await p;
var first = waitFetch(function (u) { return u.indexOf('/api/thinking') >= 0; });
dispatch(findByClass(host, 'ss-row')[0], 'click');
await sleep(10);
first.res(ok({busy: true}));
await sleep(120);
out.openedWhileBusy = __opened.length;
var second = waitFetch(function (u) { return u.indexOf('/api/thinking') >= 0; });
await sleep(400);
second.res(ok({text: 'the block', t: 5, goto: {kind: 'narration', key: 'r1'}}));
await sleep(20);
out.opened = __opened.length;
out.last = __opened[__opened.length - 1];
out.body = String(document.getElementById('msgbody').innerHTML);
""")
        self.assertEqual(out["openedWhileBusy"], 0, "a busy answer opened an empty popup")
        self.assertEqual(out["opened"], 1)
        self.assertEqual(out["last"]["title"], "Claude\u2019s thinking")
        self.assertIn("the block", out["body"])

    def test_b2_distinct_record_facets_and_richer_projection(self):
        out = _run_checked(r"""
var quick = waitFetch(u => !u.includes('deep='));
var deep = waitFetch(u => u.includes('deep=1'));
SessionSearch.mount(host, viewOf({}));
var p = SessionSearch.run('s1', 'needle');
var reply = {kind:'narration', snippet:'same', t:'2026-01-01', dup:'same'};
var bash = {kind:'command', id:'call', text:'ls', snippet:'ls', dup:'bash'};
await sleep(220);
quick.res(ok({total:3,deep:true,hits:[{...reply,id:'uuid',key:'uuid'}, {...reply,id:'uuid:1',key:'uuid:1'}, bash]}));
await sleep(20);
deep.res(ok({cursor:'',items:[{...bash,text:'ls -l',dup:'richer'},
  {kind:'output',id:'out-a',key:'result-line',step:'call',snippet:'out'},
  {kind:'output',id:'out-b',key:'result-line',step:'call',snippet:'out'},
  {kind:'thinking',id:'main',snippet:'same',dup:'same'},
  {kind:'thinking',id:'agent',agent:'a1',snippet:'same',dup:'same'}]}));
await p;
var rows = findByClass(host,'ss-row');
out.rows = rows.length;
rows.slice(0,5).forEach(click);
out.ids = __opened.map(x => x.kind === 'call' ? [x.id,x.opts.cmd,x.opts.goto.key] : x.opts.goto.key);
""")
        self.assertEqual(out["rows"], 7)
        self.assertEqual(out["ids"], ["uuid", "uuid:1", ["call", "ls -l", "call"],
                                      ["call", "", "call"], ["call", "", "call"]])

    def test_agent_result_with_gone_file_falls_back_to_popup(self):
        out = _run_checked(r"""
__navHas['session:item'] = true;
var fg = waitFetch(function (u) { return u.startsWith('/api/session_search'); });
var gone = waitFetch(u => u.startsWith('/api/agent?'));
SessionSearch.mount(host, viewOf({agents_bg: []}));
var p = SessionSearch.run('s1', 'q');
await sleep(220);
fg.res(ok({q: 'q', total: 1, hits: [
  {kind: 'narration', agent: 'gone1', text: 'agent words', snippet: 'agent words', key: 'k'}
]}));
await p;
dispatch(findByClass(host, 'ss-row')[0], 'click');
gone.res(ok({task:'',messages:[],narration:'',report:'',running:false}));
await sleep(20);
out.lookedUp = __calls.some(u => u.startsWith('/api/agent?'));
out.nav = __navOpened.length;
out.popup = __opened[__opened.length - 1];
""")
        self.assertEqual(out["nav"], 0)
        self.assertTrue(out["lookedUp"])
        self.assertEqual(out["popup"]["kind"], "text")
        self.assertIn("This agent\u2019s transcript is no longer on disk.", out["popup"]["text"])


# Use the same DOM as the render smoke, with the real boot/nav/router and
# both view openers. Only the selected session and the HTTP replies are fixtures.
_JOIN = r"""
var d = __DETAILS__.claude, urls = [], answer = {}, deepAnswer = {}, replies = {};
var sid = d.id;
pick = poll = loadSide = function () {}; // already-selected session, no background polling
setTimeout = function (fn, ms) {
  if (ms < 1000) Promise.resolve().then(fn);
  return 0;
};
clearTimeout = function () {};
fetch = function (url) {
  urls.push(url);
  var u = new URL(url, 'http://localhost');
  var data = u.pathname === '/api/session_search' ?
    (u.searchParams.has('deep') ? deepAnswer : answer) : replies[u.pathname];
  if (typeof data === 'function') data = data(u);
  return Promise.resolve({ok: data !== undefined, status: data === undefined ? 404 : 200,
    json: function () { return Promise.resolve(data || {}); }});
};
replies['/api/session'] = d;
sessions = [{id:sid, title:'Fixture session'}];
async function flush() { for (var n = 0; n < 40; n++) await Promise.resolve(); }
function prepare(mode, keepMode) {
  if (!keepMode) UI.view.set(mode);
  cur = dSid = sid; lastData = d; render(d);
  if (mode === 'cr') {
    CR.boot.ensureMounted(); CR.boot.go('detail', sid);
    CR.detail.update({session: d, sid: sid, now: d.now});
  }
}
async function searchIn(mode, keepMode) {
  prepare(mode, keepMode);
  if (mode === 'classic') {
    $('dq').value = 'needle'; doDetailSearch();
  } else {
    var input = document.querySelector('.crd-search-input');
    input.value = 'needle'; input.dispatchEvent({type:'input', target:input});
  }
  await flush();
  var host = mode === 'classic' ? $('dresults') : document.querySelector('.crd-search-results');
  return host.querySelectorAll('.ss-row');
}
function closePanes() { closeMsg(); closeDiff(); UI.modals.closeAll({silent:true}); }
function message() { return $('msgbody').textContent; }
function clickGoto() {
  var button = $('msggoto');
  if (button.style.display === 'none') throw new Error('Go to message hidden');
  // The fixture DOM does not execute inline handlers on click.
  var handler = button.getAttribute('onclick');
  if (handler !== 'goToMessage()') throw new Error('Go to message is not wired');
  goToMessage();
}
if (typeof joinBoot === 'function') joinBoot();
"""


@unittest.skipUnless(HAS_NODE, "node is required for the assembled search tests")
class TestAssembledSessionSearch(unittest.TestCase):
    def probe(self, body, *, detail=None, standalone=False, fault=None, before_boot=""):
        from scripts import bundle
        from tests.test_render_smoke import _fixture_details, _run_probe
        fixture = detail or _fixture_details()["claude"]

        def wire(js):
            if not standalone:
                # The smoke DOM parks startup timers. Run the real registration in
                # our controlled setup, without replacing any navigation handler.
                old = "  setTimeout(init, 0);\n})();"
                self.assertIn(old, js)
                js = js.replace(old, "  window.joinBoot = init;\n})();", 1)
            return fault(js) if fault else js

        return _run_probe(WEB, before_boot + _JOIN + body, details={"claude": fixture},
                          html=bundle.inlined_page() if standalone else None, mutate=wire)

    def test_browser_back_from_agent_map_restores_search_in_its_origin_view(self):
        # The smoke DOM has no history; let the real router install its listener
        # and move URL + state together, just as the browser does on Back.
        history = r"""
var entries=[], pos=-1, pop;
window.addEventListener=function(name,fn){if(name==='popstate') pop=fn;};
function visit(entry){
  var url=new URL(entry.url,location.origin);
  location.pathname=url.pathname; location.search=url.search; history.state=entry.state;
}
history.replaceState=function(state,title,url){if(pos<0) pos=0; visit(entries[pos]={state,url});};
history.pushState=function(state,title,url){entries.splice(++pos); visit(entries[pos]={state,url});};
history.back=function(){visit(entries[--pos]); pop({state:history.state});};
history.forward=function(){visit(entries[++pos]); pop({state:history.state});};
"""
        probe = r"""
d.agents_bg=[{aid:'a1',desc:'Chosen agent',state:'done'}];
answer={deep:false,hits:[{kind:'tool',agent:'a1',step:'call-1',snippet:'needle tool'}],total:41};
for(var i=1;i<41;i++) answer.hits.push({kind:'narration',snippet:'needle reply '+i,id:'reply-'+i});
replies['/api/agent']={steps:[{id:'call-1',kind:'tool',tool:'Read',label:'Tool 1'}]};
var rows=await searchIn(mode);
if(mode==='classic') $('dsearchcard').style.display='';
UI.route.sync({name:'session',sid:sid});
var host=mode==='classic' ? $('dresults') : document.querySelector('.crd-search-results');
host.querySelector('.ss-more').click();
function contents(){return host.querySelectorAll('.ss-row').map(row=>row.textContent);}
out.before=contents();
var searchCount=urls.filter(u=>u.startsWith('/api/session_search')).length;
rows[0].click(); await flush();
out.opened=[UI.view.current(), UI.modals.front().route.name, document.querySelector('.cr-amap-pane').querySelector('.is-match').getAttribute('data-step')];
openText('Call','','Tool input',null);
history.back(); await flush();
out.mode=UI.view.current(); out.after=contents(); out.closed=!UI.modals.front();
out.query=(mode==='classic' ? $('dq') : document.querySelector('.crd-search-input')).value;
out.refetched=urls.filter(u=>u.startsWith('/api/session_search')).length-searchCount;
history.forward(); await flush();
out.forward=UI.modals.front().route.name;
history.back(); await flush();
out.secondBack=[UI.view.current(),contents().length];
"""
        for mode in ("classic", "cr"):
            with self.subTest(mode=mode):
                out = self.probe(f"var mode={json.dumps(mode)};\n" + probe, before_boot=history)
                self.assertEqual(len(out["before"]), 41)
                self.assertEqual(out["opened"], ["cr", "session.agents", "call-1"])
                self.assertTrue(out["closed"])
                self.assertEqual(out["mode"], mode)
                self.assertEqual(out["after"], out["before"])
                self.assertEqual(out["query"], "needle")
                self.assertEqual(out["refetched"], 0)
                self.assertEqual(out["forward"], "session.agents")
                self.assertEqual(out["secondBack"], [mode, 41])

    def test_r10_remote_legacy_command_and_file_open_in_both_views(self):
        from bob.registry import remote_detail, search_detail_legacy
        from tests.test_render_smoke import _fixture_details
        detail = _fixture_details()["claude"]
        detail["commands"] = [{"id": "remote-cmd", "cmd": "echo needle", "ok": True}]
        detail["files"] = [{"path": "/repo/needle.py", "ref": "a1b2c3d4e5f6a7b8"}]
        detail = remote_detail(detail)
        answer = search_detail_legacy(detail, "needle")
        out = self.probe("answer = " + json.dumps(answer) + ";\n" + r"""
replies['/api/output'] = {cmd:'echo needle', out:'REMOTE-OUTPUT', ok:true};
replies['/api/diff'] = {file:d.files[0].path, ops:[{kind:'edited',diff:'+REMOTE-DIFF'}]};
replies['/api/file'] = {content:'REMOTE-DIFF'};
for (var mode of ['classic', 'cr']) {
  var rows = await searchIn(mode), seen = out[mode] = {};
  seen.rows = rows.length;
  seen.notice = rows[0].parentNode.parentNode.textContent.includes('machine running Bob');
  for (var i = 0; i < rows.length; i++) {
    closePanes(); urls.length = 0; rows[i].click(); await flush();
    if (answer.hits[i].kind === 'command') {
      seen.cmd = [urls.find(u => u.startsWith('/api/output')), message()];
    } else {
      var diff = mode === 'cr' ? document.querySelector('.cr-popout-body') : $('diffbody');
      seen.file = [urls.find(u => u.startsWith('/api/diff')), diff && diff.textContent];
    }
  }
  closePanes();
}
""", detail=detail)
        for mode in ("classic", "cr"):
            with self.subTest(mode=mode):
                seen = out[mode]
                self.assertEqual(seen["rows"], 2)
                self.assertTrue(seen["notice"])
                self.assertEqual(seen["cmd"][0], f"/api/output?id={detail['id']}&cmd=remote-cmd")
                self.assertIn("echo needle", seen["cmd"][1])
                self.assertIn("REMOTE-OUTPUT", seen["cmd"][1])
                self.assertEqual(seen["file"][0], f"/api/diff?id={detail['id']}&ref=a1b2c3d4e5f6a7b8")
                self.assertIn("REMOTE-DIFF", seen["file"][1])

    def test_r1_same_rows_and_every_kind_opens_in_both_views(self):
        out = self.probe(r"""
var t = '2026-06-22T09:00:01Z', ref = 'a1b2c3d4e5f6a7b8';
function hit(kind, extra) {
  return Object.assign({kind, t, key: 'key-'+kind, snippet:'needle-'+kind, text:'TEXT-'+kind},extra);
}
function route(name,value) { return {name:'session.'+name,value}; }
d.files = [{path:'/repo/needle.py',ref}];
d.shells = [{id:'sh1',cmd:'SHELL-COMMAND',ts:t}];
d.plan = {ref,title:'Plan',body:'PLAN-CONTENT'};
d.artifacts = [{slug:'a',title:'ARTIFACT-CONTENT',url:'https://example.com/a'}];
d.images = [{ref:'0:0',media:'image/png'}];
d.agents_bg = [{aid:'a1',desc:'Chosen agent',state:'done'}];
var first = [hit('prompt'), hit('narration'), hit('todo'), hit('note'),
  hit('decision',{decision:{open:false,answer:'DECISION-ANSWER',questions:[{q:'Which?'}]}}),
  hit('command',{id:'c1'}), hit('file',{route:route('diff',ref)}),
  hit('shell',{route:route('shell','sh1')}), hit('plan',{route:route('plan',ref)}),
  hit('artifact',{route:route('artifacts','a')}), hit('image',{route:route('image','0:0')}),
  hit('agent',{agent:'a1'})];
var deep = [hit('output',{id:'c2'}), hit('read',{id:'c3'}), hit('tool',{id:'c4'}),
  hit('edit',{route:route('diff',ref),id:'older'}), hit('thinking',{ref:':10:0'})];
answer = {deep:true,hits:first,total:first.length};
deepAnswer = {items:deep,cursor:'',share:1};
replies['/api/output'] = u => ({cmd:'CMD-CONTENT',out:'OUT-'+u.searchParams.get('cmd')});
replies['/api/diff'] = {file:d.files[0].path, ops:[{id:'older',kind:'edited',diff:'+EDIT-CONTENT'}]};
replies['/api/file'] = {content:'EDIT-CONTENT'};
replies['/api/agent'] = {report:'AGENT-REPORT',steps:[],steps_total:0};
replies['/api/shell'] = {cmd:'SHELL-COMMAND',out:'SHELL-OUTPUT'};
replies['/api/thinking'] = {text:'THINKING-CONTENT'};
for (var mode of ['classic','cr']) {
  var rows = await searchIn(mode), hits = first.concat(deep);
  out[mode] = {rows:Array.from(rows, r => r.textContent), opened:{}};
  // Agent Map switches Classic to Control Room and releases its results. Click it last.
  var clicks = Array.from(rows).sort((a,b) => Number(a.textContent.includes('needle-agent')) -
    Number(b.textContent.includes('needle-agent')));
  for (var row of clicks) {
    var h = hits.find(h => row.textContent.includes(h.snippet));
    if (!h) throw new Error('unrecognized row: '+row.textContent);
    closePanes(); prepare(mode);
    row.click(); await flush();
    var layer = UI.modals.front(), el = layer && layer.el;
    out[mode].opened[h.kind] = el ? el.textContent : '';
    if (h.kind === 'image' && el) out[mode].opened.image = el.querySelector('img')?.src;
  }
}
""")
        expected = {"prompt": "TEXT-prompt", "narration": "TEXT-narration", "todo": "TEXT-todo",
                    "note": "TEXT-note", "decision": "DECISION-ANSWER", "command": "OUT-c1",
                    "file": "EDIT-CONTENT", "shell": "SHELL-OUTPUT", "plan": "PLAN-CONTENT",
                    "artifact": "ARTIFACT-CONTENT", "image": "/api/image?", "agent": "AGENT-REPORT",
                    "output": "OUT-c2", "read": "OUT-c3", "tool": "OUT-c4", "edit": "EDIT-CONTENT",
                    "thinking": "THINKING-CONTENT"}
        self.assertEqual(out["classic"]["rows"], out["cr"]["rows"])
        for mode in ("classic", "cr"):
            self.assertEqual(set(out[mode]["opened"]), set(expected))
            for kind, text in expected.items():
                with self.subTest(mode=mode, kind=kind):
                    self.assertIn(text, out[mode]["opened"][kind])

    def test_m1b_and_r11_search_and_thinking_reach_the_matched_agent_step(self):
        out = self.probe(r"""
var t = '2026-06-22T09:00:01Z';
d.agents_bg = [{aid:'a1',desc:'Chosen agent',state:'done'}, {aid:'a2',desc:'Another',state:'done'}];
answer = {deep:true,hits:[],total:0};
deepAnswer = {items:[
  {kind:'tool',agent:'a1',step:'call-1',key:'hit-key',snippet:'needle tool',marks:[[0,6]],t},
  {kind:'thinking',agent:'a1',ref:'a1:10:0',key:'thought',snippet:'needle thinking',t}
],cursor:'',share:1,thinking_hidden:3};
replies['/api/agent'] = {report:'Final report',from:0,next:null,steps_total:2,steps:[
  {id:'call-1',kind:'tool',tool:'Read',label:'Tool 1'},
  {id:'after-thought',kind:'text',text:'Step after thinking'}
]};
replies['/api/thinking'] = {text:'Think about <img alt="plain text">',agent:'a1',agent_name:'Chosen agent',
  goto:{agent:'a1',step:'after-thought',t},t};
function match() {
  var pane = document.querySelector('.cr-amap-pane');
  var step = pane && pane.querySelector('.is-match');
  return {key:pane && pane.getAttribute('data-key'),
          step:step && step.getAttribute('data-step'),text:step && step.textContent,
          scrolled:!!(step && step._scrolledIntoView),
          url:urls.find(u => u.startsWith('/api/agent'))};
}
for (var mode of ['classic','cr']) {
  var seen = out[mode] = {};
  var rows = await searchIn(mode);
  urls.length = 0;
  rows.find(r => r.textContent.includes('needle tool')).click();
  await flush(); seen.hit = match();
  closePanes();
  rows = await searchIn(mode);
  seen.notice = rows[0].parentNode.parentNode.textContent.includes('3 thinking blocks');
  urls.length = 0;
  rows.find(r => r.textContent.includes('needle thinking')).click(); await flush();
  seen.title = $('msgtitle').textContent;
  seen.chip = $('msgwhen').textContent.includes('Thinking');
  seen.escaped = message().includes('<img alt="plain text">') && !$('msgbody').querySelector('img');
  clickGoto(); await flush(); seen.thinking = match();
  closePanes();
}
""")
        for mode in ("classic", "cr"):
            with self.subTest(mode=mode):
                seen = out[mode]
                self.assertEqual((seen["hit"]["key"], seen["hit"]["step"]), ("hit-key", "call-1"))
                self.assertTrue(seen["hit"]["scrolled"])
                self.assertIn("needle tool", seen["hit"]["text"])
                self.assertIn("agent=a1&full=1&at=call-1", seen["hit"]["url"])
                self.assertTrue(seen["notice"])
                self.assertEqual(seen["title"], "Claude’s thinking")
                self.assertTrue(seen["chip"] and seen["escaped"])
                self.assertEqual(seen["thinking"]["step"], "after-thought")
                self.assertIn("Step after thinking", seen["thinking"]["text"])
                self.assertIn("at=after-thought", seen["thinking"]["url"])

    def test_u4_standalone_search_popup_and_goto(self):
        out = self.probe(r"""
var t = '2026-06-22T09:00:01Z';
d.narrative = Array.from({length:45}, (_, i) => ({t, id:'n'+i, text:'row '+i}));
d.narrative_total = d.narrative.length;
answer = {deep:false,hits:[
  {kind:'narration', key:'n41', t, text:'STANDALONE-RESULT'},
  {kind:'thinking', key:'thought', ref:':10:0', t, snippet:'Thinking snippet'},
  {kind:'file', route:{name:'session.diff',value:'a1b2c3d4e5f6a7b8'}, text:'STANDALONE-FILE'},
  {kind:'agent', agent:'a1', key:'agent-result', text:'STANDALONE-AGENT'}
],total:4};
d.agents_bg = [{aid:'a1',desc:'An agent',state:'done'}];
replies['/api/thinking'] = {text:'STANDALONE-THOUGHT',goto:{kind:'narration',key:'n42',t}};
out.routes = [UI.nav.has('session:message'), UI.nav.has('session:item')];
out.bootView = UI.view.current();
var rows = await searchIn('classic', true);
if (rows.length) {
for (var i = 0; i < 2; i++) {
  rows[i].click(); await flush();
  out['popup'+i] = message();
  clickGoto();
  var row = $('narr').children[41+i];
  out['revealed'+i] = !!(row && row.classList.contains('reveal-hit') && row._scrolledIntoView);
}
rows[2].click(); out.file = message(); closeMsg();
rows[3].click(); out.agent = message();
}
""", standalone=True)
        self.assertEqual(out["routes"], [True, False])
        self.assertEqual(out["bootView"], "classic")
        self.assertIn("STANDALONE-RESULT", out["popup0"])
        self.assertIn("STANDALONE-THOUGHT", out["popup1"])
        self.assertTrue(out["revealed0"] and out["revealed1"])
        self.assertIn("STANDALONE-FILE", out["file"])
        self.assertIn("STANDALONE-AGENT", out["agent"])


    def test_b1_classic_goto_pages_exact_target_and_keeps_it_through_polls(self):
        out = self.probe(r"""
var t = '2026-06-22T09:00:03Z', old = '2026-06-22T09:00:01Z';
var all = Array.from({length:130}, (_, i) => ({t, id:'n'+i,text:'row '+i}));
d.narrative = all.slice(0,60); d.narrative_total = all.length;
d.requests = [{id:'older-prompt',t:old,text:'PRE-COMPACTION PROMPT'}];
answer = {deep:false,total:3,hits:[
  {kind:'narration',id:'block-126',key:'n126',t,text:'OLD HIT'},
  {kind:'prompt',id:'older-prompt',key:'older-prompt',t:old,text:'PROMPT HIT'},
  {kind:'narration',id:'deleted-block',key:'deleted',t,text:'DELETED HIT'}
]};
replies['/api/narration'] = u => {
  var off=Number(u.searchParams.get('offset')), limit=Number(u.searchParams.get('limit'));
  return {items:all.slice(off,off+limit),total:all.length};
};
var rows = await searchIn('classic', true);
var now=Date.now, elapsed=0;
Date.now=()=>now()+elapsed;
var card = $('narr').parentNode, notices=[];
toast = text => notices.push(text);
card.classList.add('collapsed');
rows[0].click(); clickGoto(); await flush();
out.pages = urls.filter(u => u.startsWith('/api/narration')).length;
out.open = !card.classList.contains('collapsed');
function hit(id) { var row = $(id).querySelector('.reveal-hit'); return row && row.textContent; }
out.first = hit('narr'); out.polls=[];
for (var i=0; i<3; i++) {
  elapsed+=2000;
  all.unshift({id:'new-'+i,t,text:'new row'});
  d.narrative = all.slice(0,60); d.narrative_total = all.length; render(d);
  var active = document.activeElement;
  out.polls.push([active.textContent, $('narr').contains(active) && active._scrolledIntoView]);
}
$('narr').scrollTop += 120;
document.dispatchEvent({type:'scroll',target:$('narr')});
render(d); out.afterScroll=$('narr').contains(document.activeElement);
rows[1].click(); clickGoto(); await flush(); out.prompt=hit('reqs');
openReq(0); out.ordinaryPrompt=$('msggoto').style.display !== 'none'; closeMsg();
openMsg(0); out.ordinaryReply=$('msggoto').style.display !== 'none'; closeMsg();
rows[2].click(); clickGoto(); await flush(); out.deleted = hit('narr'); out.notices=notices;
""", standalone=True)
        self.assertGreaterEqual(out["pages"], 2)
        self.assertTrue(out["open"])
        self.assertIn("row 126", out["first"])
        self.assertTrue(all("row 126" in text and focused for text, focused in out["polls"]))
        self.assertFalse(out["afterScroll"], "a manual scroll did not release the target")
        self.assertIn("PRE-COMPACTION PROMPT", out["prompt"])
        self.assertTrue(out["ordinaryPrompt"] and out["ordinaryReply"])
        self.assertIsNone(out["deleted"])
        self.assertTrue(any("no longer" in n for n in out["notices"]))

    def test_b6_thinking_without_reply_lands_on_owning_prompt_in_both_views(self):
        out = self.probe(r"""
var before='2026-06-22T09:01:00Z', at='2026-06-22T09:02:00Z', after='2026-06-22T09:03:00Z';
d.requests = [{id:'own',t:before,text:'OWNING PROMPT'}, {id:'new',t:after,text:'LATER PROMPT'}];
d.narrative = [];
answer = {deep:false,total:1,hits:[{kind:'thinking',key:'thought',ref:':10:0',t:at}]};
replies['/api/thinking'] = {text:'THINKING', t:at, goto:{kind:'prompt',t:at}};
for (var mode of ['classic','cr']) {
  var rows = await searchIn(mode);
  rows[0].click(); await flush(); clickGoto(); await flush();
  var target = document.querySelector(mode === 'cr' ? '.crd-entry-revealed' : '#reqs .reveal-hit');
  out[mode] = target && target.textContent;
  closePanes();
}
""")
        for mode in ("classic", "cr"):
            with self.subTest(mode=mode):
                self.assertIn("OWNING PROMPT", out[mode] or "")

    def test_b8_standalone_popup_navigation_and_focus_survive_new_slice(self):
        out = self.probe(r"""
var resolveDeep;
var deepWait = new Promise(r => { resolveDeep = r; });
var normalFetch = fetch;
fetch = (url,opts) => url.includes('deep=1') ? deepWait : normalFetch(url,opts);
answer = {deep:true,total:4,hits:[
  {kind:'prompt',text:'LEGACY PROMPT'}, {kind:'narration',text:'LEGACY REPLY'},
  {kind:'file',route:{name:'session.diff',value:'file'},text:'FALLBACK FILE'},
  {kind:'agent',agent:'a1',key:'ag',text:'FALLBACK AGENT'}
]};
var rows = await searchIn('classic', true), first = rows[0];
first.focus(); first.click(); await flush();
out.initial = $('msgnav').textContent;
resolveDeep({ok:true,json:()=>Promise.resolve({items:[{kind:'narration',id:'later',text:'LATE REPLY'}],cursor:''})});
await flush();
out.next=[];
for (var i=0; i<3; i++) { navModal(1); await flush(); out.next.push(message()); }
closeMsg();
out.focus = document.activeElement === first && $('dresults').contains(first);
out.total = $('dresults').querySelectorAll('.ss-row').length;
""", standalone=True)
        self.assertEqual(out["initial"], "1 / 4")
        self.assertEqual(out["next"], ["LEGACY REPLY", "FALLBACK FILE", "FALLBACK AGENT"])
        self.assertTrue(out["focus"])
        self.assertEqual(out["total"], 5)

    def test_b8_late_agent_fetch_opens_real_map_at_step(self):
        out = self.probe(r"""
d.agents_bg=[]; d.agent_sessions=[];
answer={deep:true,total:0,hits:[]};
deepAnswer={cursor:'',items:[{kind:'narration',id:'blk',key:'rec',agent:'a1',step:'step-1',snippet:'NEW AGENT'}]};
replies['/api/agent'] = () => ({task:'New agent',report:'NEW AGENT REPORT',running:false,
  steps:[{id:'step-1',kind:'text',t:'2026-06-22T09:00:01Z',text:'The matched step'}],steps_total:1});
var rows = await searchIn('cr');
rows[0].click(); await flush();
var layer=UI.modals.front();
out.text=layer && layer.el.textContent;
out.fetch=urls.some(url => url.startsWith('/api/agent?') && url.includes('at=step-1'));
out.nav=$('msgnav').textContent;
""")
        self.assertTrue(out["fetch"])
        self.assertIn("The matched step", out["text"] or "")
        self.assertNotIn("no longer on disk", out["text"] or "")
        self.assertEqual(out["nav"], "")

    def test_f_diff_op_highlights_only_the_routed_operation_in_classic(self):
        out = self.probe(r"""
var ref = 'a1b2c3d4e5f6a7b8';
// Markdown normally defaults to the rendered view; a matched edit must open Diff.
d.files = [{path:'/repo/needle.md',ref}];
answer = {hits:[{kind:'edit',id:'older',key:'key-old',snippet:'needle',route:{name:'session.diff',value:ref}}],total:1};
replies['/api/diff'] = {ops:[{id:'older',kind:'edited',diff:'+Older edit'},{id:'latest',kind:'edited',diff:'+Latest edit'}]};
replies['/api/file'] = {content:'Latest edit'};
var rows = await searchIn('classic');
rows[0].click(); await flush();
var picked = $('diffbody').querySelectorAll('.diffop.reveal-hit');
out.match = Array.from(picked, n => [n.getAttribute('data-op'),n.textContent,n._scrolledIntoView]);
out.mode = diffMode;
out.order = Array.from($('diffbody').querySelectorAll('.diffop'), n => n.getAttribute('data-op'));
closePanes(); prepare('classic');
await openDiff(0);
out.defaultMode = diffMode;
out.noSelection = !$('diffbody').querySelector('.reveal-hit');
""")
        self.assertEqual(out["mode"], "diff")
        self.assertEqual(out["order"], ["latest", "older"])
        self.assertEqual(len(out["match"]), 1)
        self.assertEqual(out["match"][0][0], "older")
        self.assertIn("Older edit", out["match"][0][1])
        self.assertTrue(out["match"][0][2])
        self.assertEqual(out["defaultMode"], "md")
        self.assertTrue(out["noSelection"])

    def test_f_dtimer_leaving_classic_cancels_even_an_unmounted_search(self):
        out = self.probe(r"""
prepare('classic');
var timerId = 0, pending = new Map();
setTimeout = function (fn, ms) {
  if (ms !== 180) { if (ms < 1000) Promise.resolve().then(fn); return 0; }
  pending.set(++timerId, fn); return timerId;
};
clearTimeout = function (id) { pending.delete(id); };
$('dq').value = 'STALE-CLASSIC'; doDetailSearch();
var queued = pending.get(timerId);
var neverMounted = !ssMounted;
UI.view.set('cr');
out.cancelled = neverMounted && !pending.size;
var input = document.querySelector('.crd-search-input');
CR.boot.go('detail', sid); CR.detail.update({session:d,sid,now:d.now});
input.value = 'CR-QUERY'; input.dispatchEvent({type:'input',target:input});
// The widget uses the same debounce delay. Run the latest (Control Room) timer.
var live = pending.get(timerId); pending.delete(timerId); live();
await flush();
// Model a callback already taken off the timer queue at switch time.
queued(); await flush();
out.urls = urls.filter(u => u.startsWith('/api/session_search'));
out.classicDidNotMount = !ssMounted;
""")
        self.assertTrue(out["cancelled"], "Classic's first pending debounce survived the view switch")
        self.assertTrue(out["classicDidNotMount"], "an already queued Classic callback reclaimed the widget")
        self.assertEqual(len(out["urls"]), 1)
        self.assertIn("q=CR-QUERY", out["urls"][0])


if __name__ == "__main__":
    unittest.main()
