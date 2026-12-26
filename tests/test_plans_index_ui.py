"""The cross-session Plans index (control room "Plans" pill).

Source pins for the pill/view wiring, plus a node-level render of the REAL
ext_plans.js against a mocked /api/plans: paging (100, then row 70 fetches the
next 100), the "loading next 100" row, filters as query params, the inline
preview with the shared Resume split and Open session, and live refresh from
the /api/events bridge (no second EventSource).
"""
import json
import re
import unittest

from tests import _websrc
from tests.test_cr_rail_polish import _HAS_NODE, _run_node, make_session
from tests.test_cr_rail_cap_and_selection import _dom_preamble, _DOM_MID, _bundle_js


def _css_block(css, selector):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    m = re.search(re.escape(selector) + r"(?:\s*,[^{]+)?\s*\{([^}]*)\}", css)
    return m.group(1) if m else ""


class PlansIndexSourceTests(unittest.TestCase):
    def test_ext_plans_is_a_lazy_cr_module(self):
        src = _websrc.read("ext_plans.js")
        self.assertIn("window.CR.plans = (function ()", src)
        self.assertIn("return { mount: mount, load: load, openSession: openSession }", src)
        # No second EventSource: live updates come through the boot bridge.
        self.assertNotIn("new EventSource", src)
        self.assertIn("ctx.on('events:v'", src)

    def test_index_is_server_driven(self):
        src = _websrc.read("ext_plans.js")
        self.assertIn("'/api/plans?offset='", src)
        self.assertIn("'&limit=' + PAGE", src)
        self.assertIn("PAGE = 100", src)
        self.assertIn("data.counts", src)
        self.assertIn("data.projects", src)
        self.assertIn("data.next_offset", src)
        self.assertIn("p.status_label", src)
        # Status text is never written in JS (chips use short UI words).
        for label in ("Awaiting your review", "You replied", "Being built"):
            self.assertNotIn(label, src)

    def test_infinite_scroll_observes_row_seventy(self):
        src = _websrc.read("ext_plans.js")
        self.assertIn("new IntersectionObserver", src)
        self.assertIn("rows.length - (PAGE - TRIGGER_ROW) - 1", src)
        self.assertIn("TRIGGER_ROW = 70", src)
        self.assertIn("'loading next 100'", src)

    def test_row_click_expands_with_open_session_and_shared_resume(self):
        src = _websrc.read("ext_plans.js")
        self.assertIn("'/api/plan?id='", src)
        # The control room's own Resume set (the detail header's), never the
        # classic view's ExtLaunch handlers.
        self.assertIn("termSplitOn(split, window.CR.detail.resumeHandlers(ctx, sid))", src)
        self.assertNotIn("ExtLaunch", src)
        # Open session is cross-view navigation: UI.nav only, no reach into the
        # detail view's DOM and no direct router call.
        self.assertIn("UI.nav.open('session', { id: sid, panel: 'agentplan' })", src)
        self.assertNotIn("ctx.go('detail'", src)
        self.assertNotIn("cr-view-detail", src)
        self.assertNotIn("data-panel=", src)
        # Controls are UI.* primitives; Escape belongs to UI.modals' one router.
        self.assertIn("UI.button('Open session', {", src)
        self.assertIn("UI.chip(d[1] + ' ' + n, {", src)
        self.assertIn("kind: 'filter'", src)
        self.assertIn("UI.input({", src)
        self.assertNotIn("h('button'", src)
        self.assertNotIn("Escape", src)
        self.assertIn("window.PlanReader.renderRevisions(", src)

    def test_hover_help_focus_ring_and_body_escape(self):
        src = _websrc.read("ext_plans.js")
        # Hover help is UI.tooltip (no title= on any Plans node).
        self.assertIn("UI.tooltip(when, new Date(p.updated_at * 1000).toLocaleString())", src)
        self.assertNotIn("title:", src)
        # A body that cannot go through mdBlock is escaped, never raw HTML.
        self.assertIn("mdBlock(text) : UI.esc(text)", src)
        # Rows use the one shared focus ring: the Plans sheet moves only its offset.
        css = _websrc.read("ext_plans.css")
        rule = css[css.index(".tracker-next .cr-plans-row:focus-visible {"):]
        rule = rule[:rule.index("}")]
        self.assertNotIn("outline:", rule)
        self.assertNotIn("var(--", rule)

    def test_board_pill_and_view_slot(self):
        board = _websrc.read("ext_cr_board.js")
        self.assertIn("els.viewPlans = h('div', { class: 'cr-view', id: 'cr-view-plans' })",
                      board)
        self.assertIn("els.content.appendChild(els.viewPlans)", board)
        self.assertIn("['plans', els.pillPlans]", board)
        self.assertIn("plans: els.viewPlans", board)
        self.assertIn("{label: 'Plans', run: function () { if (ctx && ctx.go) ctx.go('plans'); }}",
                      board)
        self.assertIn("s.plan.status === 'awaiting'", board)
        self.assertIn("els.pillPlans.lastChild.textContent = String(planAwaiting)", board)

    def test_boot_routes_and_event_bridge(self):
        boot = _websrc.read("ext_cr_boot.js")
        self.assertIn("(view === 'plans') ? 'plans' : 'board'", boot)
        self.assertIn("if (els.viewPlans) els.viewPlans.hidden = (view !== 'plans')", boot)
        self.assertIn("if (view === 'plans' && window.CR.plans && typeof window.CR.plans.load === 'function') window.CR.plans.load();", boot)
        self.assertIn("window.CR.openPlans = function () { setView('cr'); go('plans'); }", boot)
        self.assertIn("UI.nav.on('plans'", boot)
        self.assertIn("emit('events:v', data)", boot)
        self.assertIn("els.viewPlans = slots && slots.plans", boot)

    def test_css_is_token_only_and_wide(self):
        css = _websrc.read("ext_plans.css")
        self.assertIn(".cr-plans", css)
        self.assertIn("max-width: 1280px", css)
        self.assertIn("var(--surface-sunken)", css)
        # :not([hidden]) keeps the hidden rule winning while the view is away.
        self.assertIn(".cr-view#cr-view-plans:not([hidden])", css)
        self.assertIn("flex-direction: column", css)

    def test_plans_view_has_one_page_scroller(self):
        # One scroller: the view slot. The heading, the filters, the rows and
        # the side gutters all scroll with the wheel, and the expanded preview
        # flows in the page instead of being a second nested scroller.
        css = _websrc.read("ext_plans.css")
        slot = _css_block(css, ".tracker-next .cr-view#cr-view-plans:not([hidden])")
        self.assertIn("display: block", slot)
        self.assertIn("overflow-y: auto", slot)
        self.assertNotIn("overflow: hidden", slot)
        # Neither the wrapper nor the row list declares its own vertical scroll.
        for selector in (".tracker-next .cr-plans", ".tracker-next .cr-plans-list"):
            block = _css_block(css, selector)
            self.assertTrue(block, selector)
            self.assertNotRegex(block, r"overflow(?:-y)?\s*:\s*(?:auto|scroll)", selector)
        # The filter bar stays visible while the page scrolls, on theme tokens.
        head = _css_block(css, ".tracker-next .cr-plans-head")
        self.assertIn("position: sticky", head)
        self.assertIn("top: 0", head)
        self.assertIn("z-index: var(--z-sticky)", head)
        self.assertIn("background: var(--surface-page-tex)", head)
        # The inline preview's plan body flows in the page.
        preview = _css_block(css, ".tracker-next .cr-plans-preview-body")
        self.assertIn("max-height: none", preview)
        self.assertIn("overflow: visible", preview)


_DRIVER = r"""
var __plansLog = [];
function __plog(x) { __plansLog.push(x); }
var __wait = function () { return new Promise(function (r) { _realTimeout(r, 0); }); };

// IntersectionObserver mock: records the observed row and lets the driver fire
// the intersection callback.
var __io = null;
function __IO(cb, opts) { this.cb = cb; this.opts = opts; this.observed = []; __io = this; }
__IO.prototype.observe = function (el) { this.observed.push(el); this.last = el; };
__IO.prototype.unobserve = function () {};
__IO.prototype.disconnect = function () { this.disconnected = true; };
window.IntersectionObserver = __IO;

var __plans = [];
for (var i = 0; i < 250; i++) {
  __plans.push({
    sid: 'sid-' + i, title: 'Plan ' + i, project: i % 2 ? 'alpha' : 'beta',
    cwd: '/tmp/p' + i, path: '/tmp/plans/sid-' + i + '-drafts/plan-for-review.md',
    kind: 'draft', updated_at: 2000000 - i, status: i < 2 ? 'awaiting' : (i % 3 ? 'replied' : 'building'),
    status_label: i < 2 ? 'Awaiting your review' : (i % 3 ? 'You replied' : 'Being built'),
    revisions: null, live: false, unread: false
  });
}
var __counts = { awaiting: 2, replied: 167, building: 81, unknown: 0, all: 250 };
var __detail = {
  plan: {
    path: '/tmp/plans/sid-0-drafts/plan-for-review.md', kind: 'draft', title: 'Plan 0',
    body: '# Plan 0\n\nDo the thing.\n', truncated: false, updated_at: 2000000,
    status: 'awaiting', status_label: 'Awaiting your review',
    revisions: [{n: 1, t: '2026-12-24T10:00:00Z', tool: 'Write', by: 'session',
                 agent: null, added: 3, removed: 0, has_body: true}],
    edited_outside: false, edited_outside_at: null
  }
};
var __requests = [];
window.fetch = function (url) {
  __requests.push(String(url));
  if (String(url).indexOf('/api/plans?') === 0) {
    var m = /[?&]offset=(\d+)/.exec(url);
    var off = m ? parseInt(m[1], 10) : 0;
    var page = __plans.slice(off, off + 100);
    var next = off + page.length;
    return Promise.resolve({ok: true, json: function () { return Promise.resolve({
      plans: page, total: 250, offset: off,
      next_offset: next < 250 ? next : null,
      counts: __counts, projects: ['alpha', 'beta'], now: 2000100
    }); }});
  }
  if (String(url).indexOf('/api/plan?') === 0) {
    return Promise.resolve({ok: true, json: function () { return Promise.resolve(__detail); }});
  }
  return Promise.resolve({ok: false, json: function () { return Promise.resolve({}); }});
};

var __handlers = {};
var __nav = [];
var ctx = {
  on: function (name, fn) { (__handlers[name] = __handlers[name] || []).push(fn); },
  emit: function () {},
  go: function (view, sid) { __nav.push([view, sid || null]); },
  fmt: { relTime: function (s) { return Math.max(0, Math.round(s)) + 's ago'; } },
  markdown: function (t) { var d = document.createElement('div'); d.textContent = t; return d; }
};

// The shared fake DOM appends on insertBefore and has no replaceChild/firstChild;
// the live refresh patches rows in place, so give elements made from here on both.
makeReal = (function (orig) {
  return function (tag) {
    var el = orig(tag);
    function detach(c) { if (c && c.parentNode && c.parentNode._children) {
      var i = c.parentNode._children.indexOf(c); if (i >= 0) c.parentNode._children.splice(i, 1); } }
    el.insertBefore = function (c, ref) {
      if (!c) return c; detach(c);
      var i = ref ? el._children.indexOf(ref) : -1;
      if (i < 0) el._children.push(c); else el._children.splice(i, 0, c);
      c.parentNode = el; return c;
    };
    el.replaceChild = function (n, o) {
      var i = el._children.indexOf(o); if (i < 0) return o;
      detach(n); el._children.splice(i, 1, n); n.parentNode = el; o.parentNode = null; return o;
    };
    Object.defineProperty(el, 'firstChild', { get: function () { return el._children[0] || null; } });
    return el;
  };
})(makeReal);

var root = makeReal('div');
docBody.appendChild(root);
window.CR.board.mount(root, ctx);
var slots = window.CR.board.viewSlots();
window.CR.plans.mount(slots.plans, ctx);

function rows() { return queryAllReal(slots.plans, '.cr-plans-row'); }
function text(node) { return allTextIn(node); }

(async function () {
  var out = {};
  __handlers['view:changed'].forEach(function (fn) { fn({view: 'plans'}); });
  window.CR.plans.load();
  await __wait(); await __wait();
  out.firstCount = rows().length;
  out.firstUrl = __requests[0];
  out.loadingRow = (function () {
    // The loading row is removed as soon as the page lands; check the
    // non-reset path below instead.
    return null;
  })();
  out.observedIndex = __io ? __io.observed.indexOf(__io.last) : -1;
  out.observedIsRow70 = __io && __io.last === rows()[69];
  out.observerRootIsSlot = !!(__io && __io.opts && __io.opts.root === slots.plans);
  out.chipText = text(queryAllReal(slots.plans, '.cr-plans-chips')[0]);
  out.projectOptions = queryAllReal(slots.plans, '.cr-plans-select')[0]._children.map(function (o) {
    return o._children[0] ? o._children[0].textContent : '';
  });

  // Fire the sentinel: next 100.
  __io.cb([{isIntersecting: true}]);
  out.loadingRowWhileFetching = (function () {
    var more = queryAllReal(slots.plans, '.cr-plans-more')[0];
    return more ? text(more) : null;
  })();
  await __wait(); await __wait();
  out.secondCount = rows().length;
  out.secondUrl = __requests[1];
  out.observedIsRow170 = __io && __io.last === rows()[169];

  // Filters ride the query string.
  var chips = queryAllReal(slots.plans, '.cr-plans-chip');
  var awaitingChip = chips.filter(function (c) { return c.getAttribute('data-status') === 'awaiting'; })[0];
  awaitingChip._listeners.click({stopPropagation: function () {}});
  await __wait(); await __wait();
  out.statusUrl = __requests[__requests.length - 1];

  var select = queryAllReal(slots.plans, '.cr-plans-select')[0];
  select.value = 'alpha';
  select._listeners.change();
  await __wait(); await __wait();
  out.projectUrl = __requests[__requests.length - 1];

  var search = queryAllReal(slots.plans, '.cr-plans-search')[0];
  window.setTimeout = function (fn) { fn(); return 1; };
  search.value = 'money';
  search._listeners.input();
  await __wait(); await __wait();
  out.searchUrl = __requests[__requests.length - 1];
  window.setTimeout = function () { return 0; };

  var dates = queryAllReal(slots.plans, '.cr-plans-date');
  dates[0].value = '2026-12-01';
  dates[0]._listeners.change();
  await __wait(); await __wait();
  out.dateUrl = __requests[__requests.length - 1];

  // Row click expands the inline preview.
  var firstRow = rows()[0];
  firstRow._listeners.click({target: firstRow, stopPropagation: function () {}});
  await __wait(); await __wait();
  out.planUrl = __requests[__requests.length - 1];
  var previews = queryAllReal(slots.plans, '.cr-plans-preview');
  out.previewVisible = previews[0] ? previews[0].hidden === false : null;
  var body = queryAllReal(slots.plans, '.cr-plans-preview-body')[0];
  out.previewBody = body ? body.innerHTML : '';
  out.previewHasResume = previews[0] ? queryAllReal(previews[0], '.tsplit').length > 0 : false;
  var __pvBtn = previews[0] ? queryAllReal(previews[0], '.tsplit-primary')[0] : null;
  out.previewResumePrimaryClass = __pvBtn ? __pvBtn.className : null;
  var __rowBtn = rows()[0] ? queryAllReal(rows()[0], '.tsplit-primary')[0] : null;
  out.rowResumePrimaryClass = __rowBtn ? __rowBtn.className : null;
  var openBtn = queryAllReal(slots.plans, '.cr-plans-open-session')[0];
  var __navOpen = [];
  UI.nav.open = function (target, args) { __navOpen.push([target, args]); };
  var navBefore = __nav.length;
  openBtn._listeners.click({stopPropagation: function () {}});
  out.openNav = __navOpen[__navOpen.length - 1] || null;
  out.openCtxGo = __nav.length - navBefore;
  // Second click closes.
  firstRow._listeners.click({target: firstRow, stopPropagation: function () {}});
  out.previewClosed = previews[0] ? previews[0].hidden === true : null;

  // /api/events bridge: refresh only on a moved `plans` counter or a listed session,
  // patching in place (open preview, loaded pages and scroll position kept).
  __io.cb([{isIntersecting: true}]);
  await __wait(); await __wait();
  out.loadedBeforeEvents = rows().length;
  var row0 = rows()[0];
  row0._listeners.click({target: row0, stopPropagation: function () {}});
  await __wait(); await __wait();
  var list = queryAllReal(slots.plans, '.cr-plans-list')[0];
  slots.plans.scrollTop = 500;
  function fire(data) { __handlers['events:v'].forEach(function (fn) { fn(data); }); }
  function previewOpen() {
    var pv = queryAllReal(slots.plans, '.cr-plans-preview').filter(function (p) { return !p.hidden; });
    return pv.length === 1 && allTextIn(pv[0]).indexOf('Plan 0') >= 0;
  }
  var before = __requests.length;
  fire({list: 10, plans: 7, sessions: []});           // first counter seen: refresh
  await __wait(); await __wait();
  out.eventUrl = __requests[before];
  out.eventFetches = __requests.length - before;
  before = __requests.length;
  fire({list: 11, plans: 7, sessions: ['other']});    // same counter, unlisted session
  await __wait(); await __wait();
  out.unchangedFetches = __requests.length - before;
  before = __requests.length;
  fire({list: 12, plans: 7, sessions: ['sid-5']});    // a listed session changed
  await __wait(); await __wait();
  out.listedFetches = __requests.length - before;
  __plans.unshift({sid: 'sid-new', title: 'Plan new', project: 'alpha', cwd: '/tmp/pn',
                   path: '/tmp/plans/sid-new-drafts/plan-for-review.md', kind: 'draft',
                   updated_at: 2000050, status: 'awaiting', status_label: 'Awaiting your review',
                   revisions: null, live: false, unread: false});
  __plans[1] = Object.assign({}, __plans[1], {title: 'Plan 0 edited'});
  before = __requests.length;
  fire({list: 13, plans: 8, sessions: []});           // the plans counter moved
  await __wait(); await __wait();
  out.movedFetches = __requests.length - before;
  out.movedUrl = __requests[before];
  out.rowsAfter = rows().length;
  out.firstTitle = text(queryAllReal(slots.plans, '.cr-plans-row-title')[0]);
  out.patchedTitle = text(queryAllReal(slots.plans, '.cr-plans-row-title')[1]);
  out.previewKept = previewOpen();
  out.scrollKept = slots.plans.scrollTop;

  // The Plans pill counts server rows whose plan.status is "awaiting".
  window.CR.board.update({sessions: __BOARD_SESSIONS__, now: 2000100});
  var pills = queryAllReal(root, '.cr-pill');
  var plansPill = pills.filter(function (p) { return text(p).indexOf('Plans') === 0; })[0];
  out.pillCountText = plansPill && plansPill.lastChild ? plansPill.lastChild.textContent : null;

  console.log('===PLANS_INDEX===' + JSON.stringify(out));
})().catch(function (e) {
  console.log('===PLANS_INDEX===' + JSON.stringify({fatal: String(e && e.stack || e)}));
});
"""


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestPlansIndexRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        board_sessions = [
            make_session("p1", 2000000, plan={"status": "awaiting"}),
            make_session("p2", 2000000, plan={"status": "replied"}),
            make_session("p3", 2000000, plan={"status": "awaiting"}),
        ]
        driver = _DRIVER.replace("__BOARD_SESSIONS__", json.dumps(board_sessions))
        script = 'var _realTimeout = setTimeout;\n' + _dom_preamble() + _bundle_js() + _DOM_MID + driver
        rc, stdout, stderr = _run_node(script)
        if rc != 0:
            raise AssertionError("node failed (%d)\n%s\n%s" % (rc, stdout[-4000:], stderr[-4000:]))
        idx = stdout.find("===PLANS_INDEX===")
        if idx < 0:
            raise AssertionError("marker missing\n%s\n%s" % (stdout[-4000:], stderr[-4000:]))
        cls.out = json.loads(stdout[idx + len("===PLANS_INDEX==="):].strip().splitlines()[0])

    def test_no_fatal(self):
        self.assertNotIn("fatal", self.out, self.out.get("fatal"))

    def test_first_page_is_100_and_row_seventy_is_observed(self):
        self.assertEqual(self.out["firstCount"], 100)
        self.assertIn("offset=0", self.out["firstUrl"])
        self.assertIn("limit=100", self.out["firstUrl"])
        self.assertTrue(self.out["observedIsRow70"])

    def test_row70_observer_roots_on_the_view(self):
        # The view slot is the one page-level scroller, so the sentinel must be
        # observed against it, never against the inner .cr-plans-list box.
        self.assertTrue(self.out.get("observerRootIsSlot"),
                        "row-70 observer must root on the mounted view slot")

    def test_second_page_appends_and_shows_loading_row(self):
        self.assertEqual(self.out["loadingRowWhileFetching"], "loading next 100")
        self.assertEqual(self.out["secondCount"], 200)
        self.assertIn("offset=100", self.out["secondUrl"])
        self.assertTrue(self.out["observedIsRow170"])

    def test_chips_and_projects_come_from_the_server(self):
        self.assertIn("Awaiting 2", self.out["chipText"])
        self.assertIn("Replied 167", self.out["chipText"])
        self.assertIn("Building 81", self.out["chipText"])
        self.assertIn("All 250", self.out["chipText"])
        self.assertEqual(self.out["projectOptions"], ["All projects", "alpha", "beta"])

    def test_filters_are_query_params(self):
        self.assertIn("status=awaiting", self.out["statusUrl"])
        self.assertIn("project=alpha", self.out["projectUrl"])
        self.assertIn("q=money", self.out["searchUrl"])
        self.assertIn("from=2026-12-01", self.out["dateUrl"])
        for url in (self.out["statusUrl"], self.out["projectUrl"],
                    self.out["searchUrl"], self.out["dateUrl"]):
            self.assertIn("offset=0", url)
            self.assertIn("limit=100", url)

    def test_row_click_expands_preview_with_body_resume_and_open_session(self):
        self.assertIn("/api/plan?id=sid-0", self.out["planUrl"])
        self.assertTrue(self.out["previewVisible"])
        self.assertIn("Plan 0", self.out["previewBody"])
        self.assertIn("mdh", self.out["previewBody"])
        self.assertTrue(self.out["previewHasResume"])
        # The Resume split is a themed control-room button in BOTH places it is
        # rendered (the row and the preview), not an unstyled native <button>.
        self.assertIn("crd-btn", self.out["previewResumePrimaryClass"])
        self.assertIn("crd-btn", self.out["rowResumePrimaryClass"])
        self.assertEqual(self.out["openNav"], ["session", {"id": "sid-0", "panel": "agentplan"}])
        self.assertEqual(self.out["openCtxGo"], 0)
        self.assertTrue(self.out["previewClosed"])

    def test_events_bridge_reloads_from_zero(self):
        self.assertIn("offset=0", self.out["eventUrl"])
        self.assertEqual(self.out["eventFetches"], 1)

    def test_events_refresh_only_on_plans_or_listed_session(self):
        self.assertEqual(self.out["unchangedFetches"], 0)
        self.assertEqual(self.out["listedFetches"], 1)
        self.assertEqual(self.out["movedFetches"], 1)
        self.assertIn("offset=0", self.out["movedUrl"])

    def test_events_refresh_patches_in_place(self):
        self.assertGreater(self.out["loadedBeforeEvents"], 100)
        self.assertEqual(self.out["rowsAfter"], self.out["loadedBeforeEvents"] + 1)
        self.assertEqual(self.out["firstTitle"], "Plan new")
        self.assertEqual(self.out["patchedTitle"], "Plan 0 edited")
        self.assertTrue(self.out["previewKept"])
        self.assertEqual(self.out["scrollKept"], 500)

    def test_pill_count_is_the_server_awaiting_rows(self):
        self.assertEqual(self.out["pillCountText"], "2")


if __name__ == "__main__":
    unittest.main()