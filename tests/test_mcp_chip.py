"""Behavior of the shared MCP header control using the real SPA functions."""
import unittest

from aitracker.page import build_page
from tests._tsplit_dom import HAS_NODE, FAKE_DOM, extract, read, run


def go(body):
    source = read('app.js')
    js = (FAKE_DOM + '\nconst mcpReloadErrors={}; const MCPCHIPS=[]; let mcpChipListeners=false;\n'
          + extract(source, 'renderMcpReload') + '\n' + extract(source, 'renderMcpChip')
          + '\nwindow.confirm=()=>false; function copyText(){}\n'
          + '(async function(){\n' + body + '\n})().catch(e=>{console.error(e.stack);process.exit(1);});')
    return run(js)


class TestMcpChip(unittest.TestCase):
    def test_slot_next_to_status_pill(self):
        page = build_page()
        self.assertRegex(page, r'crd-pill crd-pill-state"></span>\'\s*\+\s*\'<span class="wrapchip" data-wrap-head="1" hidden></span>\'\s*\+\s*\'<span class="crd-mcp-slot"></span>')
        self.assertRegex(page, r'id=activebadge[^>]*>.*?</span><span class=wrapchip id=hwrap data-wrap-head="1" hidden></span><span id=ov_mcpchip>')
        self.assertNotIn('crd-mcp-notice', page)
        self.assertNotIn('ov_mcp_row', page)
        self.assertNotIn('innerHTML', extract(read('app.js'), 'renderMcpChip'))

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_stale_chip_popover_has_reload(self):
        result = go('''
const host=mount(document.createElement('span'));
const rows=Array.from({length:5},(_,i)=>({name:i===0?'<img>':'s'+i,scope:'user',type:'http',status:i<3?'active':'not-loaded',note:''}));
const d={id:'sid',mcp:{servers:rows,chip:'MCP 3 +1',summary:'3 active',stale:true,missing:['s4'],reload:{allowed:true}}};
renderMcpChip(host,d); const w=host._mcp;
console.log('OUT:'+JSON.stringify({visible:!w.det.hidden,chip:w.sum.textContent,warn:w.det.classList.contains('mcpchip-warn'),n:w.list.children.length,name:w.list.children[0].children[0].textContent,reload:w.reload.children.some(x=>x.tagName==='BUTTON'&&x.textContent==='Reload MCP')}));
''')
        self.assertEqual(result, {'visible': True, 'chip': 'MCP 3 +1', 'warn': True, 'n': 5, 'name': '<img>', 'reload': True})

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_popover_clamped_to_viewport(self):
        result = go('''
const host=mount(document.createElement('span')); window.innerWidth=768; window.innerHeight=1024;
renderMcpChip(host,{id:'x',mcp:{servers:[{name:'s',status:'active'}]}}); const w=host._mcp;
w.sum.getBoundingClientRect=()=>({left:500,right:550,bottom:40});
w.pop.getBoundingClientRect=()=>({width:380});
w.det.open=true; dispatch(w.det,'toggle'); const flipped={left:w.pop.style.left,top:w.pop.style.top};
w.det.open=false; dispatch(w.det,'toggle'); const closed={left:w.pop.style.left,top:w.pop.style.top};
window.innerWidth=1280;w.det.open=true; dispatch(w.det,'toggle'); const normal={left:w.pop.style.left,top:w.pop.style.top};
window.innerWidth=375;w.det.open=false;dispatch(w.det,'toggle');w.det.open=true;dispatch(w.det,'toggle');
console.log('OUT:'+JSON.stringify({flipped,closed,normal,phone:{left:w.pop.style.left,top:w.pop.style.top}}));
''')
        self.assertEqual(result, {'flipped': {'left': '170px', 'top': '44px'},
                                  'closed': {'left': '', 'top': ''},
                                  'normal': {'left': '500px', 'top': '44px'},
                                  'phone': {'left': '', 'top': '44px'}})

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_open_state_survives_poll(self):
        result = go('''
const host=mount(document.createElement('span'));
const d={id:'sid',mcp:{servers:[{name:'s',scope:'user',type:'http',status:'active',note:''}],chip:'MCP 1 +1',summary:'one',stale:true,reload:{allowed:true}}};
renderMcpChip(host,d);const w=host._mcp,button=w.reload.children[0];w.det.open=true;renderMcpChip(host,d);
console.log('OUT:'+JSON.stringify({same:host._mcp.det===w.det,open:w.det.open,button:button===w.reload.children[0]}));
''')
        self.assertEqual(result, {'same': True, 'open': True, 'button': True})

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_escape_restores_focus_only_inside_chip(self):
        result = go('''
const host=mount(document.createElement('span'));
renderMcpChip(host,{id:'s',mcp:{servers:[{name:'s',status:'active'}],stale:true,reload:{allowed:true}}});
const w=host._mcp, button=w.reload.children[0], outside=mount(document.createElement('button'));
w.det.open=true;button.focus();dispatch(document,'keydown',{key:'Escape'});
const inner={open:w.det.open,focus:document.activeElement===w.sum};
w.det.open=true;outside.focus();dispatch(document,'keydown',{key:'Escape'});
console.log('OUT:'+JSON.stringify({inner,outside:{open:w.det.open,focus:document.activeElement===outside}}));
''')
        self.assertEqual(result, {'inner': {'open': False, 'focus': True},
                                  'outside': {'open': False, 'focus': True}})

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_session_switch_closes_and_retargets(self):
        result = go('''
const host=mount(document.createElement('span'));
const m={servers:[{name:'s',status:'active'}],stale:true,missing:['new'],reload:{allowed:true}};
renderMcpChip(host,{id:'s1',mcp:m});const w=host._mcp,button=w.reload.children[0];w.det.open=true;
renderMcpChip(host,{id:'s2',mcp:m});const replacement=w.reload.children[0];
fetchImpl=()=>Promise.resolve({status:200,json:()=>Promise.resolve({needs_confirm:true})});
await replacement.onclick();
console.log('OUT:'+JSON.stringify({open:w.det.open,replaced:button!==replacement,session:JSON.parse(fetchCalls[0].opts.body).session}));
''')
        self.assertEqual(result, {'open': False, 'replaced': True, 'session': 's2'})

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_hidden_without_servers_and_no_reload_when_fresh(self):
        result = go('''
const host=mount(document.createElement('span'));renderMcpChip(host,{id:'x',mcp:null});const w=host._mcp;const hidden=w.det.hidden;
renderMcpChip(host,{id:'x',mcp:{servers:[{name:'s',scope:'user',type:'',status:'active',note:''}],stale:false,missing:[],chip:'MCP 1'}});
const visible=!w.det.hidden,buttons=w.reload.children.filter(x=>x.tagName==='BUTTON').length,footer=w.reload.textContent;
renderMcpChip(host,{id:'x',mcp:{servers:[{name:'s',status:'failed',note:'failed to start'}],stale:false,missing:[],chip:'MCP 0'}});
console.log('OUT:'+JSON.stringify({hidden,visible,buttons,footer,failedFooter:w.reload.textContent}));
''')
        self.assertEqual(result, {'hidden': True, 'visible': True, 'buttons': 0,
                                  'footer': 'All configured servers are loaded.', 'failedFooter': ''})
