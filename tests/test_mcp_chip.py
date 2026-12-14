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
        self.assertRegex(page, r'crd-pill crd-pill-state"></span>\'\s*\+\s*\'<span class="crd-mcp-slot"></span>')
        self.assertRegex(page, r'id=activebadge[^>]*>.*?</span><span id=ov_mcpchip>')
        self.assertNotIn('crd-mcp-notice', page)
        self.assertNotIn('ov_mcp_row', page)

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
    def test_open_state_survives_poll(self):
        result = go('''
const host=mount(document.createElement('span'));
const d={id:'sid',mcp:{servers:[{name:'s',scope:'user',type:'http',status:'active',note:''}],chip:'MCP 1 +1',summary:'one',stale:true,reload:{allowed:true}}};
renderMcpChip(host,d);const w=host._mcp,button=w.reload.children[0];w.det.open=true;renderMcpChip(host,d);
console.log('OUT:'+JSON.stringify({same:host._mcp.det===w.det,open:w.det.open,button:button===w.reload.children[0]}));
''')
        self.assertEqual(result, {'same': True, 'open': True, 'button': True})

    @unittest.skipUnless(HAS_NODE, 'node required')
    def test_hidden_without_servers_and_no_reload_when_fresh(self):
        result = go('''
const host=mount(document.createElement('span'));renderMcpChip(host,{id:'x',mcp:null});const w=host._mcp;const hidden=w.det.hidden;
renderMcpChip(host,{id:'x',mcp:{servers:[{name:'s',scope:'user',type:'',status:'active',note:''}],stale:false,missing:[],chip:'MCP 1'}});
console.log('OUT:'+JSON.stringify({hidden,visible:!w.det.hidden,buttons:w.reload.children.filter(x=>x.tagName==='BUTTON').length,footer:w.reload.textContent}));
''')
        self.assertEqual(result, {'hidden': True, 'visible': True, 'buttons': 0, 'footer': 'All configured servers are loaded.'})
