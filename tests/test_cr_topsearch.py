"""The Control Room header search shares the server search and session navigation."""
import json
import unittest

from tests.test_cr_rail_polish import _HAS_NODE, _read_page, _extract_script_content, _run_node, make_session, NOW
from tests.test_cr_rail_cap_and_selection import _dom_preamble, _DOM_MID, _extract_marker_json
from aitracker import help_content


class TestTopSearchPage(unittest.TestCase):
    def test_header_search_replaces_control_room_boxes(self):
        page = _read_page()
        self.assertTrue("id: 'cr-topsearch-input'" in page)
        self.assertFalse('function railRowsFor(' in page)
        self.assertFalse("class: 'cr-rail-search" in page)
        self.assertTrue('.cr-topsearch-pop { position: fixed;' in page)
        self.assertTrue('getBoundingClientRect()' in page)

    def test_palette_does_not_open_a_terminal(self):
        page = _read_page()
        self.assertTrue('function paletteRows(' in page)
        self.assertFalse('CR.term.open(sid)' in page)

    def test_phone_search_is_available_without_host_gating(self):
        page = _read_page()
        self.assertTrue('.cr-topsearch.is-open:not(.cr-topsearch--float)' in page)
        self.assertFalse('.remote .cr-topsearch' in page)
        self.assertFalse('location.hostname' in page[page.index('function paletteRows('):page.index('function bindSearchKey(')])


@unittest.skipUnless(_HAS_NODE, 'node not available')
class TestTopSearchBehavior(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sessions = [make_session('one', NOW-10, title='First'), make_session('two', NOW-20, title='Second')]
        tail = r'''
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
var navigations = [], events = [], requests = [], documentKeys = [], termShown = false, dialogShown = false;
var originalQuery = document.querySelector;
document.querySelector = function (sel) {
  if (sel === '.cr-term-overlay.is-open') return termShown ? {} : null;
  if (sel === '.cr-dialog-layer[aria-hidden="false"]') return dialogShown ? {} : null;
  if (sel === '.cr-term-overlay.is-open, .cr-dialog-layer[aria-hidden="false"]') return termShown || dialogShown ? {} : null;
  return originalQuery(sel);
};
document.addEventListener = function (type, fn) { if (type === 'keydown') documentKeys.push(fn); };
var originalMake = makeReal;
makeReal = function (tag) {
  var el = originalMake(tag);
  el.getBoundingClientRect = function () { return {left: 10, right: 250, top: 10, bottom: 45, width: 240}; };
  el.focus = function () { document.activeElement = el; };
  el.blur = function () { document.activeElement = null; };
  el.contains = function (node) { for (var n=node; n; n=n.parentNode) if (n === el) return true; return false; };
  return el;
};
window.innerWidth = 1400; window.innerHeight = 900;
window.fetch = function (url) {
  requests.push(url);
  return Promise.resolve({ok:true, headers:{get:function (key) { return key === 'X-Search-Truncated' ? '1' : null; }}, json:function () { return Promise.resolve([
    {id:'auggie:old',title:'<img src=x onerror=boom> Foo',project:'old',snippet:'foo text',mtime:NOW},
    {id:'one',title:'Foo one',project:'here',snippet:'foo second',mtime:NOW-1}
  ]); }});
};
window.setTimeout = function (fn) { fn(); return 1; };
window.clearTimeout = function () {};
var handlers = {};
var ctx = {on:function (name,fn) { handlers[name]=fn; }, go:function (v,id) { navigations.push([v,id||null]); }, emit:function (v) { events.push(v); if (v === 'dialog:close') dialogShown = false; }};
window.CR.term = {close:function () { events.push('term:close'); termShown = false; }, open:function () { events.push('pty:open'); }};
window.CR.board.mount(root, ctx);
window.CR.board.update({sessions:SESSIONS, now:NOW});
var input = findByAttr(root, 'id', 'cr-topsearch-input');
if (!input) { console.log('===TOPSEARCH==='+JSON.stringify({missing:true})); process.exit(0); }
input._listeners.focus({target:input});
var initialPop = findByAttr(root, 'id', 'cr-topsearch-list');
var viewLabels = queryAllReal(initialPop, '.cr-topsearch-view').map(allTextIn);
function shortcut(meta, ctrl, inside) {
  var event = {key:'k', metaKey:meta, ctrlKey:ctrl, target:{tagName:'TEXTAREA', closest:function () { return inside ? {} : null; }},
    prevented:false, preventDefault:function () { this.prevented=true; }, stopPropagation:function () {}};
  documentKeys.forEach(function (fn) { fn(event); });
  return event.prevented;
}
var ctrlInTerminal = shortcut(false, true, true);
var metaInTerminal = shortcut(true, false, true);
var metaFocused = document.activeElement === input;
var ctrlOutside = shortcut(false, true, false);
var slots = window.CR.board.viewSlots(); slots.board.hidden = true;
handlers['view:changed']({view:'detail'}); document.activeElement = null;
shortcut(true, false, false); var detailFocused = document.activeElement === input;
handlers['view:changed']({view:'sessions'}); document.activeElement = null;
shortcut(true, false, false); var sessionsFocused = document.activeElement === input;
slots.board.hidden = false; handlers['view:changed']({view:'board'});
window.CR.board.update({sessions:SESSIONS, now:NOW});
termShown = true;
shortcut(true, false, true);
var floated = queryAllReal(root, '.cr-topsearch')[0].classList.contains('cr-topsearch--float');
input.value = 'foo'; input._listeners.input({target:input});
(async function () {
  await new Promise(function (r) { _realTimeout(r, 0); });
  await new Promise(function (r) { _realTimeout(r, 0); });
  window.CR.board.update({sessions:SESSIONS, now:NOW});
  var pop = findByAttr(root, 'id', 'cr-topsearch-list');
  var rows = queryAllReal(pop, '.cr-topsearch-hit');
  var rail = queryAllReal(root, '.cr-rail')[0];
  function countTag(node, tag) { return (node.tagName === tag ? 1 : 0) + (node._children || []).reduce(function (n,c) { return n + countTag(c, tag); }, 0); }
  var data = {missing:false, query:uiState.get('query',''), requests:requests,
    ids:rows.map(function (r) { return r.getAttribute('data-id'); }),
    text:allTextIn(pop), marks:queryAllReal(pop,'.cr-topsearch-mark').length, images:countTag(pop,'IMG'),
    views:viewLabels, ctrlInTerminal:ctrlInTerminal, metaInTerminal:metaInTerminal, metaFocused:metaFocused, ctrlOutside:ctrlOutside, detailFocused:detailFocused, sessionsFocused:sessionsFocused, floated:floated,
    position:[pop.style.left,pop.style.top],
    rail:queryAllReal(rail,'.cr-rail-row').length, inputValue:input.value,
    oldBoxes:queryAllReal(root,'.cr-rail-search').length};
  var all = queryAllReal(pop,'.cr-topsearch-all')[0];
  if (all) all._listeners.click({target:all,stopPropagation:function(){}});
  dialogShown = true;
  input._listeners.focus({target:input});
  rows = queryAllReal(pop,'.cr-topsearch-hit');
  if (rows.length) rows[0]._listeners.click({target:rows[0],stopPropagation:function(){}});
  data.hidden = pop.hidden;
  input._listeners.focus({target:input});
  function key(k) { input._listeners.keydown({key:k,preventDefault:function(){},stopPropagation:function(){}}); }
  key('ArrowDown'); key('Enter');
  data.navigation = navigations.slice();
  input._listeners.focus({target:input}); key('Escape');
  data.cleared = uiState.get('query',''); data.hiddenAfterEscape = pop.hidden; data.events = events;
  console.log('===TOPSEARCH==='+JSON.stringify(data));
})().catch(function (e) { console.error(e.stack); process.exit(1); });
'''
        script = 'var _realTimeout = setTimeout;\n' + _dom_preamble() + _extract_script_content(_read_page()) + _DOM_MID + '\nvar NOW=' + str(NOW) + '; var SESSIONS=' + json.dumps(sessions) + ';\n' + tail
        rc, stdout, stderr = _run_node(script)
        if rc:
            raise AssertionError(stderr)
        cls.data = _extract_marker_json(stdout, '===TOPSEARCH===')

    def test_one_server_search_and_server_order_for_both_providers(self):
        self.assertFalse(self.data.get('missing'))
        self.assertEqual(self.data['query'], 'foo')
        self.assertEqual([x for x in self.data['requests'] if '/api/search?' in x], ['/api/search?q=foo'])
        self.assertEqual(self.data['ids'], ['auggie:old', 'one'])

    def test_truncated_search_displays_refinement_hint(self):
        self.assertIn('More results — refine your search.', self.data['text'])

    def test_hit_text_is_safe_and_selection_uses_detail_navigation(self):
        self.assertIn('<img src=x onerror=boom>', self.data['text'])
        self.assertGreater(self.data['marks'], 0)
        self.assertEqual(self.data['images'], 0)
        self.assertEqual(self.data['navigation'], [['sessions', None], ['detail', 'auggie:old'], ['detail', 'auggie:old']])
        self.assertTrue(self.data['hidden'])
        self.assertEqual(self.data['cleared'], '')
        self.assertTrue(self.data['hiddenAfterEscape'])

    def test_palette_and_shortcuts_never_steal_terminal_ctrl_k(self):
        self.assertEqual(self.data['views'], ['Board', 'Sessions', 'Insights', 'Plans', 'Terminals', 'Config'])
        self.assertFalse(self.data['ctrlInTerminal'])
        self.assertTrue(self.data['metaInTerminal'])
        self.assertTrue(self.data['metaFocused'])
        self.assertTrue(self.data['ctrlOutside'])
        self.assertTrue(self.data['detailFocused'])
        self.assertTrue(self.data['sessionsFocused'])
        self.assertTrue(self.data['floated'])
        self.assertEqual(self.data['events'], ['term:close', 'dialog:close'])
        self.assertEqual(self.data['position'], ['10px', '49px'])

    def test_query_does_not_filter_the_rail(self):
        self.assertEqual(self.data['rail'], 2)
        self.assertEqual(self.data['oldBoxes'], 0)


@unittest.skipUnless(_HAS_NODE, 'node not available')
class TestTopSearchStaleResponses(unittest.TestCase):
    def test_persisted_query_starts_a_search_at_mount(self):
        tail = r'''
var requested=[];
window.setTimeout=function (fn) { fn(); return 1; }; window.clearTimeout=function () {};
window.fetch=function (url) { requested.push(url); return Promise.resolve({json:function () { return Promise.resolve([]); }}); };
var root=makeReal('div'); root.isConnected=true; docBody.appendChild(root);
window.CR.board.mount(root, {});
console.log('===PERSISTED==='+JSON.stringify(requested));
'''
        preamble = _dom_preamble() + "\n_STORAGE['tracker.uiState']=JSON.stringify({query:'remembered'});\n"
        script = preamble + _extract_script_content(_read_page()) + _DOM_MID + tail
        rc, stdout, stderr = _run_node(script)
        self.assertEqual(rc, 0, stderr)
        self.assertEqual(_extract_marker_json(stdout, '===PERSISTED==='), ['/api/plans/counts', '/api/search?q=remembered'])

    def test_old_response_cannot_overwrite_new_query_or_a_clear(self):
        tail = r'''
var root=makeReal('div'); root.isConnected=true; docBody.appendChild(root);
window.CR.board.mount(root, {}); window.CR.board.update({sessions:[],now:NOW});
var input=findByAttr(root,'id','cr-topsearch-input'); input.blur=function () {};
window.setTimeout=function (fn) { fn(); return 1; }; window.clearTimeout=function () {};
var pending={}; window.fetch=function (url) { var q=decodeURIComponent(url.split('=')[1]); return new Promise(function (resolve) { pending[q]=resolve; }); };
function type(q) { input.value=q; input._listeners.input({target:input}); }
function reply(q,id) { pending[q]({json:function () { return Promise.resolve([{id:id,title:id,project:'p',mtime:NOW}]); }}); }
(async function () {
  type('old'); type('new'); reply('new','new-result');
  await new Promise(function (r) { _realTimeout(r,0); });
  reply('old','old-result'); await new Promise(function (r) { _realTimeout(r,0); });
  var pop=findByAttr(root,'id','cr-topsearch-list');
  var ids=queryAllReal(pop,'.cr-topsearch-hit').map(function (r) { return r.getAttribute('data-id'); });
  type('pending'); input._listeners.keydown({key:'Escape',preventDefault:function(){},stopPropagation:function(){}});
  reply('pending','late-result'); await new Promise(function (r) { _realTimeout(r,0); });
  input._listeners.focus({target:input});
  console.log('===STALE==='+JSON.stringify({ids:ids,query:uiState.get('query',''),text:allTextIn(pop)}));
})().catch(function (e) { console.error(e.stack); process.exit(1); });
'''
        script = 'var _realTimeout=setTimeout;\n' + _dom_preamble() + _extract_script_content(_read_page()) + _DOM_MID + '\nvar NOW=' + str(NOW) + ';\n' + tail
        rc, stdout, stderr = _run_node(script)
        self.assertEqual(rc, 0, stderr)
        data = _extract_marker_json(stdout, '===STALE===')
        self.assertEqual(data['ids'], ['new-result'])
        self.assertEqual(data['query'], '')
        self.assertNotIn('late-result', data['text'])


@unittest.skipUnless(_HAS_NODE, 'node not available')
class TestTopSearchHelpSection(unittest.TestCase):
    """The palette answers from the same Setup and Help index, with the same
    `?`/`>` prefixes as the help screen."""

    @classmethod
    def setUpClass(cls):
        manifest = help_content.manifest()
        state = {"cfg": {
            "LIVE_WINDOW": {"value": 120, "default": 300},
            "GATEWAY": {"value": "anthropic", "default": "anthropic"},
        }}
        tail = r'''
var out = {};
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.help.setData(window.__HELP_MANIFEST__, window.__HELP_STATE__);
window.setTimeout = function (fn) { fn(); return 1; };
window.clearTimeout = function () {};
window.fetch = function (url) {
  var body = url.indexOf('/api/search') === 0 ? [] : {};
  return Promise.resolve({headers:{get:function () { return null; }},
    json:function () { return Promise.resolve(body); }});
};
window.CR.board.mount(root, {});
window.CR.board.update({sessions: [], now: NOW});
var input = findByAttr(root, 'id', 'cr-topsearch-input');
function type(q) { input.value = q; input._listeners.input({target: input}); }
function pop() { return findByAttr(root, 'id', 'cr-topsearch-list'); }
function headings() {
  return queryAllReal(pop(), '.cr-topsearch-heading').map(allTextIn);
}
type('LIVE_WINDOW');
var rows = queryAllReal(pop(), '.cr-topsearch-help');
out.liveHelp = rows.length;
out.liveFirstKind = rows.length ? rows[0].getAttribute('data-kind') : null;
out.liveText = allTextIn(pop());
type('?pin');
out.questionSessions = headings().filter(function (t) { return t === 'Sessions'; }).length;
out.questionHelp = queryAllReal(pop(), '.cr-topsearch-help').length;
type('>');
var kinds = queryAllReal(pop(), '.cr-topsearch-help').map(function (r) {
  return r.getAttribute('data-kind');
});
out.gtOnly = kinds.length > 0 && kinds.every(function (k) {
  return k === 'Setting' || k === 'Action';
});
console.log('===TOPSEARCH_HELP===' + JSON.stringify(out));
'''
        script = "\n".join([
            _dom_preamble(),
            "window.__HELP_MANIFEST__ = " + json.dumps(manifest) + ";",
            "window.__HELP_STATE__ = " + json.dumps(state) + ";",
            _extract_script_content(_read_page()),
            _DOM_MID,
            "var NOW=" + str(NOW) + ";",
            tail,
        ])
        rc, stdout, stderr = _run_node(script)
        if rc:
            raise AssertionError(stderr)
        cls.data = _extract_marker_json(stdout, '===TOPSEARCH_HELP===')

    def test_setting_result_appears_with_live_value(self):
        self.assertGreater(self.data['liveHelp'], 0)
        self.assertEqual(self.data['liveFirstKind'], 'Setting')
        self.assertIn('LIVE_WINDOW = 120', self.data['liveText'])
        self.assertIn('Changed from default', self.data['liveText'])

    def test_question_prefix_hides_sessions(self):
        self.assertEqual(self.data['questionSessions'], 0)
        self.assertGreater(self.data['questionHelp'], 0)

    def test_gt_prefix_only_offers_settings_and_actions(self):
        self.assertTrue(self.data['gtOnly'])
