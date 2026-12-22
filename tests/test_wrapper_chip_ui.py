"""Wrapper labels share one painter across detail, lists, cards and resume."""
import re
import unittest

from aitracker.page import build_page
from tests._tsplit_dom import HAS_NODE, FAKE_DOM, extract, read, run


class TestWrapperChipUI(unittest.TestCase):
    def test_shared_helper_is_the_only_painter(self):
        app = read('app.js')
        self.assertEqual(app.count('function wrapperChipParts('), 1)
        self.assertIn('paintWrapperChip($("hwrap"),m.wrapper,d.id||cur,m.wrapper_silent_gateway)', app)
        for name in ('ext_cr_board.js', 'ext_cr_detail.js', 'ext_models.js'):
            self.assertNotRegex(read(name), r'conf-["\']\s*\+\s*.*confidence')

    def test_cr_heading_slot_right_before_mcp(self):
        page = build_page()
        self.assertRegex(page, r'data-wrap-head="1" hidden></span>\'\s*\+\s*\'<span class="crd-mcp-slot">')
        self.assertIn('meta.wrapper, session.id || meta.sessionId, meta.wrapper_silent_gateway', extract(read('ext_cr_detail.js'), 'renderHeader'))

    def test_rail_cards_sidebar_search_render_it(self):
        app, board = read('app.js'), read('ext_cr_board.js')
        self.assertIn('[dirLine, modelChip(s), wrapChip(s)]', board)
        self.assertIn('dirLine || s.model_label || s.wrapper', board)
        self.assertIn('if (wc) head.appendChild(wc);', board)
        self.assertIn('wrapperChipHtml(s.wrapper)', extract(app, 'sessionRow'))
        self.assertIn('wrapper: known ? (known.wrapper || null) : null', extract(board, 'decorateSearchHits'))
        self.assertIn('wrapperChipHtml((byId.get(s.id)||{}).wrapper)', extract(app, 'renderSide'))

    def test_escaping(self):
        app = read('app.js')
        html, el = extract(app, 'wrapperChipHtml'), extract(app, 'wrapperChipEl')
        self.assertIn('esc(p.text)', html)
        self.assertIn('esc(p.title)', html)
        self.assertIn('textContent=p.text', el)
        self.assertIn('title=p.title', el)
        self.assertNotIn('innerHTML', el)

    def test_resume_guard_reads_any_heading_chip(self):
        source = read('ext_models.js')
        self.assertNotIn("getElementById('hwrap')", source)
        guard = extract(source, 'shownHeadChip')
        self.assertIn('[data-wrap-head="1"]', guard)
        self.assertIn('dataset.sessionId === sid', guard)
        self.assertIn('shownHeadChip(sid)', extract(source, 'resumeChoice'))

    def test_not_hidden_on_phone(self):
        # Walk balanced media blocks, including nested CSS, instead of missing multiline rules.
        page = build_page()
        css = page.split('<style>', 1)[1].split('</style>', 1)[0]
        for m in re.finditer(r'@media\b[^\{]*\{', css):
            depth, i = 1, m.end()
            while depth and i < len(css):
                depth += (css[i] == '{') - (css[i] == '}')
                i += 1
            body = css[m.end():i - 1]
            self.assertNotRegex(body, r'\.wrapchip(?:-mini)?(?:\s*[,\{]|\s*\[[^]]*\]\s*\{)[^{}]*\{?[^{}]*display\s*:\s*none')

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_render_escape_and_clear_session_identity(self):
        app = read('app.js')
        funcs = '\n'.join(extract(app, n) for n in ('wrapperChipParts', 'wrapperChipHtml', 'wrapperChipEl', 'paintWrapperChip'))
        js = FAKE_DOM + '\nconst esc=s=>(s||"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));\n' + funcs + r'''
const w={name:'<img>',path:'x" onmouseover="bad',note:'<note>',confidence:'exact'};
const html=wrapperChipHtml(w), mini=wrapperChipEl(w), head=document.createElement('span');head.dataset={};
paintWrapperChip(head,w,'one',true);
const first={text:head.textContent,path:head.dataset.wrapperPath,sid:head.dataset.sessionId,silent:head.dataset.silentGateway};
paintWrapperChip(head,null,'two',false);
const cleared={hidden:head.hidden,text:head.textContent,title:head.title,keys:Object.keys(head.dataset)};
paintWrapperChip(head,{name:'second',path:'/two'},'two',false);
console.log('OUT:'+JSON.stringify({html,mini:{text:mini.textContent,title:mini.title},first,cleared,second:{sid:head.dataset.sessionId,path:head.dataset.wrapperPath,silent:head.dataset.silentGateway},empty:wrapperChipHtml(null),elEmpty:wrapperChipEl(null)}));
'''
        result = run(js)
        self.assertIn('&lt;img&gt;', result['html'])
        self.assertIn('&quot;', result['html'])
        self.assertNotIn('<img>', result['html'])
        self.assertEqual(result['mini'], {'text': '<img>', 'title': 'x" onmouseover="bad · <note>'})
        self.assertEqual(result['first'], {'text': '<img>', 'path': 'x" onmouseover="bad', 'sid': 'one', 'silent': '1'})
        self.assertEqual(result['cleared'], {'hidden': True, 'text': '', 'title': '', 'keys': []})
        self.assertEqual(result['second'], {'sid': 'two', 'path': '/two', 'silent': ''})
        self.assertEqual(result['empty'], '')
        self.assertIsNone(result['elEmpty'])

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_search_hits_copy_only_known_wrapper(self):
        source = read('ext_cr_board.js')
        js = FAKE_DOM + '\n' + extract(source, 'decorateSearchHits') + r'''
const w={name:'claude-mix',path:'/bin/wrapper'};
const rows=decorateSearchHits([{id:'known'},{id:'unknown'},{id:'empty'}], [{id:'known',wrapper:w},{id:'empty',wrapper:null}]);
console.log('OUT:'+JSON.stringify(rows.map(x=>x.wrapper)));
'''
        self.assertEqual(run(js), [{'name': 'claude-mix', 'path': '/bin/wrapper'}, None, None])

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_visible_heading_silent_and_changed_path_guards(self):
        source = read('ext_models.js')
        js = (FAKE_DOM + '\n' + extract(source, 'shownHeadChip') + '\n' + extract(source, 'resumeControl')
              + '\n' + extract(source, 'setBusy') + '\n' + extract(source, 'resumeChoice')) + r'''
let chips=[];document.querySelectorAll=()=>chips;
let response={wrapper:{path:'/current',confidence:'exact'},silent_gateway:false};
fetchImpl=()=>Promise.resolve({ok:true,json:()=>Promise.resolve(response)});
function el(){throw new Error('picker');}
const mk=(sid,path,silent,hidden,visible)=>({hidden,offsetParent:visible?{}:null,dataset:{sessionId:sid,wrapperPath:path,silentGateway:silent?'1':''}});
(async()=>{
  chips=[mk('sid','/stale-classic',true,true,true),mk('sid','/shown-cr',true,false,true)];
  const silent=await resumeChoice('sid',false);
  chips=[mk('other','/other',true,false,true),mk('sid','/shown-cr',false,false,true)];
  let changed;try{await resumeChoice('sid',false)}catch(e){changed=e.message}
  chips=[mk('sid','/invisible',true,false,false),mk('other','/other',true,false,true)];
  const ignored=await resumeChoice('sid',false);
  console.log('OUT:'+JSON.stringify({silent,changed,ignored}));
})().catch(e=>{console.error(e.stack);process.exit(1)});
'''
        self.assertEqual(run(js), {'silent': {'resume_gateway_path': '/shown-cr'}, 'changed': 'picker', 'ignored': '/current'})


if __name__ == '__main__':
    unittest.main()
