"""Client half of the board/Sessions paging contract (reconcile fixes 2-4).

Drives the real assembled bundle under tests/test_cr_rail_polish's tracked
DOM harness with an IntersectionObserver stub and a fetch stub:

  * the older feed starts at offset=0 of the server's older set (the polled
    window is not a prefix of that set, so its length is not a cursor);
  * the footer denominator is polled visible rows + the older total;
  * a changed poll re-arms an exhausted feed, so a row pushed past rank 200 is
    still reachable without a reload;
  * the board sentinel never grows the board on its own: the observer's
    immediate callback at scrollTop 0 is inert, and a user scroll grows it;
  * the Sessions sentinel never advances the pager by itself.

Stdlib only; skips without node.
"""
import json
import os
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
sys.path.insert(0, _ROOT)

from tests.test_cr_rail_polish import (  # noqa: E402
    NOW, _HAS_NODE, _REAL_DOM_PREAMBLE, _REAL_DOM_MID,
    _extract_script_content, _read_page, _run_node, make_session,
)

_MARKER = "===BOARD_PAGING_JSON_START==="

_PROLOGUE = r"""
var HANDLERS = {};
var CTX = {
  on: function (name, fn) { (HANDLERS[name] = HANDLERS[name] || []).push(fn); },
  emit: function (name, payload) { (HANDLERS[name] || []).forEach(function (fn) { fn(payload); }); },
  go: function () {}
};
function fire(name, payload) { (HANDLERS[name] || []).forEach(function (fn) { fn(payload); }); }
var NOW = %(now)d;
var root = makeReal('div');
docBody.appendChild(root);

// IntersectionObserver stub: records every observe() and lets the driver fire
// the callback of the observer currently watching a given element class.
var OBSERVED = [];
var OBSERVERS = [];
window.IntersectionObserver = function (cb) {
  var rec = {
    cb: cb, els: [],
    observe: function (el) { this.els.push(el); OBSERVED.push(el); OBSERVERS.push(this); },
    disconnect: function () {}
  };
  return rec;
};
function observedCount(cls) {
  return OBSERVED.filter(function (el) {
    return el && el._classes && el._classes.has(cls);
  }).length;
}
function fireObserver(cls, isIntersecting) {
  var hits = OBSERVERS.filter(function (o) {
    return o.els.some(function (el) { return el && el._classes && el._classes.has(cls); });
  });
  if (!hits.length) return 0;
  var o = hits[hits.length - 1];
  o.cb([{ isIntersecting: isIntersecting, target: o.els[0] }]);
  return hits.length;
}

// Capture listeners: UI.h uses addEventListener, which the base shim no-ops.
var _origCreate = document.createElement;
document.createElement = function (tag) {
  var el = _origCreate(tag);
  el.addEventListener = function (t, fn) {
    (el._listeners = el._listeners || {})[t] = fn;
  };
  return el;
};

window.CR.board.mount(root, CTX);
function poll(sessions) { window.CR.board.update({ sessions: sessions, now: NOW }); }
function emit(out) {
  console.log("%(marker)s");
  console.log(JSON.stringify(out));
}
function text(sel) {
  var el = queryAllReal(root, sel)[0];
  return el ? allTextIn(el) : null;
}
function flush() {
  var p = Promise.resolve();
  for (var i = 0; i < 10; i++) p = p.then(function () {});
  return p;
}
"""


def _driver(tail, now=NOW):
    bundle = _extract_script_content(_read_page())
    prologue = _PROLOGUE % {"now": now, "marker": _MARKER}
    return "\n".join([_REAL_DOM_PREAMBLE, bundle, _REAL_DOM_MID, prologue, tail])


def _run(tail, now=NOW):
    returncode, stdout, stderr = _run_node(_driver(tail, now))
    if returncode != 0:
        raise AssertionError(
            "board paging driver failed (exit %d)\n--- stdout ---\n%s\n--- stderr ---\n"
            % (returncode, stdout, stderr)
        )
    idx = stdout.find(_MARKER)
    if idx < 0:
        raise AssertionError("marker not found in node output:\n" + stdout)
    return json.loads(stdout[idx + len(_MARKER):].strip())


def _sessions(n, prefix="s"):
    return [make_session("%s%03d" % (prefix, i), NOW - i, ended=False) for i in range(n)]


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestOlderFeedCursor(unittest.TestCase):
    def test_first_page_starts_at_offset_zero_not_polled_length(self):
        tail = r"""
var urls = [];
window.fetch = function (url) {
  urls.push(String(url));
  return Promise.resolve({ok: true, json: function () {
    return Promise.resolve({rows: [], total: 0, next: null});
  }});
};
var sessions = %s;
poll(sessions);
window.CR.board.ensureOlderRows(function () {});
flush().then(function () {
  emit({urls: urls});
});
""" % json.dumps(_sessions(200) + _sessions(10, "a"))
        out = _run(tail)
        self.assertTrue(out["urls"], "no older-page fetch happened")
        self.assertIn("offset=0", out["urls"][0])
        self.assertNotIn("before", out["urls"][0])
        self.assertNotIn("offset=210", out["urls"][0])

    def test_footer_counts_polled_plus_older_total(self):
        tail = r"""
window.fetch = function (url) {
  return Promise.resolve({ok: true, json: function () {
    return Promise.resolve({rows: [], total: 30, next: null});
  }});
};
var sessions = %s;
poll(sessions);
window.CR.board.ensureOlderRows(function () {});
flush().then(function () {
  poll(sessions);
  emit({footer: text('.cr-capfooter-count'), visible: window.CR.board.visibleBoardTiles().length});
});
""" % json.dumps(_sessions(230))
        out = _run(tail)
        self.assertEqual("8 of 260", out["footer"])
        self.assertEqual(8, out["visible"])

    def test_changed_poll_rearms_an_exhausted_feed(self):
        tail = r"""
var urls = [];
window.fetch = function (url) {
  urls.push(String(url));
  return Promise.resolve({ok: true, json: function () {
    return Promise.resolve({rows: [], total: 30, next: null});
  }});
};
var sessions = %s;
poll(sessions);
window.CR.board.ensureOlderRows(function () {});
flush().then(function () {
  var grown = sessions.concat([%s]);
  poll(grown);
  window.CR.board.ensureOlderRows(function () {});
  return flush();
}).then(function () {
  emit({urls: urls});
});
""" % (json.dumps(_sessions(230)), json.dumps(make_session("new", NOW - 1, ended=False)))
        out = _run(tail)
        self.assertEqual(2, len(out["urls"]))
        self.assertIn("offset=0", out["urls"][1])


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestBoardSentinelGating(unittest.TestCase):
    def test_mount_arms_the_sentinel_once(self):
        tail = r"""
var sessions = %s;
poll(sessions);
emit({observes: observedCount('cr-board-sentinel')});
""" % json.dumps(_sessions(30))
        out = _run(tail)
        self.assertEqual(1, out["observes"])

    def test_observer_grows_only_after_a_user_scroll(self):
        tail = r"""
window.fetch = function () {
  return Promise.resolve({ok: true, json: function () {
    return Promise.resolve({rows: [], total: 0, next: null});
  }});
};
var sessions = %s;
poll(sessions);
fireObserver('cr-board-sentinel', true);
poll(sessions);
fireObserver('cr-board-sentinel', true);
var before = window.CR.board.visibleBoardTiles().length;
var scroller = queryAllReal(root, '.cr-board-scroll')[0];
scroller.scrollTop = 50;
fireObserver('cr-board-sentinel', true);
var after = window.CR.board.visibleBoardTiles().length;
emit({before: before, after: after});
""" % json.dumps(_sessions(40))
        out = _run(tail)
        self.assertEqual(8, out["before"])
        self.assertEqual(32, out["after"])


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestSessionsSentinelGating(unittest.TestCase):
    def test_sessions_pager_does_not_advance_itself(self):
        tail = r"""
var extraRows = %s;
window.fetch = function (url) {
  if (String(url).indexOf('/api/list/page') === 0) {
    return Promise.resolve({ok: true, json: function () {
      return Promise.resolve({rows: extraRows, total: 254, next: 24});
    }});
  }
  return Promise.resolve({ok: true, json: function () { return Promise.resolve({}); }});
};
var sessions = %s;
fire('view:changed', {view: 'sessions'});
poll(sessions);
var nextBtn = queryAllReal(root, '.cr-sessions-pager-btn')[1];
for (var i = 0; i < 9; i++) nextBtn._listeners.click();
var labelBefore = queryAllReal(root, '.cr-sessions-pager-label')[0].textContent;
var list = queryAllReal(root, '.cr-sessions-list')[0];
list.scrollTop = 1;
fireObserver('cr-sessions-sentinel', true);
flush().then(function () {
  emit({before: labelBefore,
        after: queryAllReal(root, '.cr-sessions-pager-label')[0].textContent});
});
""" % (
            json.dumps([make_session("x%d" % i, NOW - 1000 - i, ended=False)
                        for i in range(24)]),
            json.dumps(_sessions(230)),
        )
        out = _run(tail)
        self.assertEqual("226–230 of 230", out["before"])
        self.assertEqual("226–250 of 254", out["after"])


if __name__ == "__main__":
    unittest.main()